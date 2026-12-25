"""Applier: gated write-back with fresh fetch, version check, backup, verify and rollback."""

from __future__ import annotations

import json
from pathlib import Path

from app.applier.hashing import canonical_hash, version_of
from app.config import Settings
from app.errors import (
    ApprovalRequiredError,
    SourceUnavailableError,
    StaleWorkflowError,
    ValidationError,
    VerificationMismatchError,
)
from app.models.patch import Patch
from app.models.pr import ApplyResult
from app.patches.ops import apply_patch_to_original
from app.sources.file_source import utc_now
from app.store import Store


class Applier:
    """The only component allowed to write a workflow. Requires a recorded human approval."""

    def __init__(self, source, store: Store, settings: Settings) -> None:
        self.source = source
        self.store = store
        self.settings = settings

    def _backup(self, workflow_id: str, workflow: dict) -> str:
        directory = Path(self.settings.backups_dir)
        directory.mkdir(parents=True, exist_ok=True)
        backup_id = f"bk_{workflow_id}_{len(list(directory.glob('*.json'))) + 1:04d}"
        path = directory / f"{backup_id}.json"
        path.write_text(json.dumps(workflow, indent=2), encoding="utf-8")
        return self.store.save_backup(workflow_id, version_of(workflow), str(path))

    def _restore_backup(self, backup_id: str) -> dict:
        backup = self.store.get_backup(backup_id)
        if backup is None:
            raise SourceUnavailableError("Backup record not found")
        return json.loads(Path(backup["path"]).read_text(encoding="utf-8"))

    def apply(self, approval_id: str, mode: str | None = None, actor: str = "human") -> ApplyResult:
        """Apply an approved patch to the freshly fetched original workflow and verify it."""
        approval = self.store.get_approval(approval_id)
        if approval is None:
            raise ApprovalRequiredError("Approval record not found; a human must approve first")
        if approval.get("decision") != "approved":
            raise ApprovalRequiredError("Approval record is not an approval")
        pr = self.store.get_pull_request(approval["pr_id"])
        if pr is None:
            raise ApprovalRequiredError("Pull request for this approval was not found")
        if pr.get("status") not in ("APPROVED",):
            raise ApprovalRequiredError(f"Pull request status is {pr.get('status')}; approval required")
        if pr["patch"]["patch_id"] != approval["patch_id"]:
            raise ApprovalRequiredError("Approval does not match the pull request patch")

        chosen_mode = (mode or approval.get("write_mode") or self.settings.write_mode_default).upper()
        if chosen_mode not in ("A", "B"):
            raise ValidationError("Only write modes A and B are supported; mode C is disabled")

        patch = Patch.model_validate(pr["patch"])
        workflow_id = pr["workflow_id"]
        current = self.source.get_workflow(workflow_id)
        before_hash = canonical_hash(current)
        current_version = version_of(current)

        if current_version != patch.base_version:
            self.store.set_pull_request_status(pr["pr_id"], "ABORTED_STALE")
            self.store.add_audit(
                actor=actor,
                action="apply",
                workflow_id=workflow_id,
                patch_id=patch.patch_id,
                before_hash=before_hash,
                result="ABORTED_STALE",
            )
            raise StaleWorkflowError(
                "Workflow changed after analysis; re-analyze",
                details={"expected_version": patch.base_version, "current_version": current_version},
            )

        backup_id = self._backup(workflow_id, current)
        patched = apply_patch_to_original(current, patch.ops)
        original_active = bool(current.get("active", False))

        if chosen_mode == "A":
            patched["name"] = f"[EntropyAI v2] {patched.get('name', 'workflow')}"
            patched["active"] = False
            target_id = self.source.create_workflow(patched)
            expected = {**patched, "id": target_id}
        else:
            patched["active"] = original_active
            self.source.update_workflow(workflow_id, patched)
            target_id = workflow_id
            expected = patched

        fetched = self.source.get_workflow(target_id)
        after_hash = canonical_hash(fetched)
        expected_hash = canonical_hash(expected)
        if after_hash != expected_hash:
            self._rollback(chosen_mode, workflow_id, target_id, backup_id)
            self.store.add_audit(
                actor=actor,
                action="rollback",
                workflow_id=workflow_id,
                patch_id=patch.patch_id,
                before_hash=before_hash,
                after_hash=after_hash,
                result="ROLLED_BACK",
            )
            self.store.set_pull_request_status(pr["pr_id"], "ROLLED_BACK")
            raise VerificationMismatchError(
                "Write verification failed; rolled back",
                details={"expected_hash": expected_hash, "fetched_hash": after_hash},
            )

        if chosen_mode == "A" and bool(fetched.get("active", False)):
            self._rollback(chosen_mode, workflow_id, target_id, backup_id)
            raise VerificationMismatchError("Created copy is active; rolled back")

        audit_id = self.store.add_audit(
            actor=actor,
            action="apply",
            workflow_id=workflow_id,
            patch_id=patch.patch_id,
            before_hash=before_hash,
            after_hash=after_hash,
            result="APPLIED",
        )
        self.store.set_pull_request_status(pr["pr_id"], "APPLIED")
        result = ApplyResult(
            mode=chosen_mode,
            target_workflow_id=target_id,
            source_mode=getattr(self.source, "mode", self.settings.source_mode),
            verified=True,
            before_hash=before_hash,
            after_hash=after_hash,
            backup_id=backup_id,
            audit_id=audit_id,
            target_name=str(fetched.get("name", "")),
            active=bool(fetched.get("active", False)),
            rolled_back=False,
            created_at=utc_now(),
        )
        self.store.save_write_result(result.model_dump())
        self.store.update_pull_request_payload(pr["pr_id"], {"apply_result": result.model_dump()})
        return result

    def verify_applied(self, pr_id: str, actor: str = "human") -> dict:
        """Re-fetch the written target and compare its hash with the recorded after_hash."""
        pr = self.store.get_pull_request(pr_id)
        if pr is None:
            raise ValidationError(f"Pull request '{pr_id}' not found")
        applied = pr.get("apply_result") or {}
        target_id = applied.get("target_workflow_id")
        if not target_id:
            raise ValidationError("No applied copy recorded for this pull request")
        expected = str(applied.get("after_hash", ""))
        fetched = self.source.get_workflow(target_id)
        observed = canonical_hash(fetched)
        verified = observed == expected
        audit_id = self.store.add_audit(
            actor=actor,
            action="verify",
            workflow_id=pr["workflow_id"],
            patch_id=pr["patch"]["patch_id"],
            before_hash=expected,
            after_hash=observed,
            result="VERIFIED" if verified else "MISMATCH",
        )
        return {
            "pr_id": pr_id,
            "target_workflow_id": target_id,
            "target_name": str(fetched.get("name", "")),
            "active": bool(fetched.get("active", False)),
            "expected_hash": expected,
            "observed_hash": observed,
            "verified": verified,
            "audit_id": audit_id,
        }

    def rollback(self, pr_id: str, actor: str = "human") -> dict:
        """Undo an applied write: delete the Mode A copy or restore the Mode B backup."""
        from app.errors import NotFoundError, ValidationError

        pr = self.store.get_pull_request(pr_id)
        if pr is None:
            raise NotFoundError(f"Pull request '{pr_id}' not found")
        if pr.get("status") != "APPLIED":
            raise ValidationError(
                f"Pull request status is {pr.get('status')}; only an applied change can be rolled back"
            )
        info = pr.get("apply_result") or {}
        mode = str(info.get("mode", "A"))
        if mode == "A":
            target_id = info.get("target_workflow_id")
            if target_id and hasattr(self.source, "delete_workflow"):
                self.source.delete_workflow(target_id)
        else:
            backup_id = info.get("backup_id")
            if backup_id:
                original = self._restore_backup(backup_id)
                self.source.update_workflow(pr["workflow_id"], original)
        audit_id = self.store.add_audit(
            actor=actor,
            action="rollback",
            workflow_id=pr["workflow_id"],
            patch_id=pr["patch"]["patch_id"],
            before_hash=info.get("after_hash"),
            after_hash=info.get("before_hash"),
            result="ROLLED_BACK",
        )
        self.store.update_pull_request_payload(pr_id, {"status": "ROLLED_BACK"})
        return {
            "rolled_back": True,
            "pr_id": pr_id,
            "mode": mode,
            "target_workflow_id": info.get("target_workflow_id"),
            "workflow_id": pr["workflow_id"],
            "audit_id": audit_id,
        }

    def _rollback(self, mode: str, workflow_id: str, target_id: str, backup_id: str) -> None:
        """Undo a write: delete the created copy (Mode A) or restore the backup (Mode B)."""
        if mode == "A":
            if hasattr(self.source, "delete_workflow"):
                self.source.delete_workflow(target_id)
            return
        original = self._restore_backup(backup_id)
        self.source.update_workflow(workflow_id, original)
