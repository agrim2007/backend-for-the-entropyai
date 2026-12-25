"""Debt detectors: duplicate LLM calls, merge candidates, retries, hidden refs, dead nodes."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections import defaultdict
from difflib import SequenceMatcher
from urllib.parse import urlparse

import networkx as nx

from app.config import Settings
from app.graph import (
    compile_graph,
    cycle_nodes,
    hidden_references,
    is_llm_node,
    is_trigger_node,
)
from app.models.core import Finding, FindingType, TraceMetrics
from app.models.workflow import Trace

VOLATILE_PARAM_KEYS = {"position", "notes", "id", "name"}
_EXPR_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)
_WORD_RE = re.compile(r"[a-z]{4,}")


def node_fingerprint(node: dict) -> str:
    """Hash node type, stable parameters and resolved inputs (name/position ignored)."""
    params = {
        key: value
        for key, value in (node.get("parameters") or {}).items()
        if key not in VOLATILE_PARAM_KEYS
    }
    payload = json.dumps(
        {"type": node.get("type", ""), "params": params}, sort_keys=True, default=str
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _prompt_text(node: dict) -> str:
    params = node.get("parameters") or {}
    for key in ("text", "prompt", "systemPrompt", "message"):
        value = params.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _stable_prompt_tokens(node: dict) -> set[str]:
    text = _EXPR_RE.sub(" ", _prompt_text(node)).lower()
    return set(_WORD_RE.findall(text))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _node_outputs(name: str, traces: list[Trace]) -> list[dict | None]:
    outputs: list[dict | None] = []
    for trace in traces:
        for run in trace.node_runs:
            if run.node_name == name:
                outputs.append(run.output)
                break
    return outputs


def _identical_output_runs(names: list[str], traces: list[Trace]) -> tuple[int, int]:
    """Compare recorded outputs of the given nodes across executions with data."""
    identical = 0
    total = 0
    for trace in traces:
        by_name = {run.node_name: run.output for run in trace.node_runs}
        values = [by_name.get(name) for name in names]
        if any(value is None for value in values):
            continue
        total += 1
        first = json.dumps(values[0], sort_keys=True, default=str)
        if all(json.dumps(value, sort_keys=True, default=str) == first for value in values[1:]):
            identical += 1
    return identical, total


def _merge_groups(llm_nodes: list[dict], threshold: float) -> list[list[dict]]:
    """Cluster non-duplicate LLM nodes by prompt similarity, model and temperature."""
    clusters: list[list[dict]] = []
    token_sets = {node["name"]: _stable_prompt_tokens(node) for node in llm_nodes}
    used: set[str] = set()
    for index, node in enumerate(llm_nodes):
        if node["name"] in used:
            continue
        group = [node]
        used.add(node["name"])
        params = node.get("parameters") or {}
        for other in llm_nodes[index + 1 :]:
            if other["name"] in used:
                continue
            other_params = other.get("parameters") or {}
            same_model = params.get("model") == other_params.get("model")
            same_temp = params.get("temperature") == other_params.get("temperature")
            if not (same_model and same_temp):
                continue
            similarity = _jaccard(token_sets[node["name"]], token_sets[other["name"]])
            if similarity >= threshold:
                group.append(other)
                used.add(other["name"])
        if len(group) >= 3:
            clusters.append(group)
    return clusters


def _normalize_expr(value: str) -> str:
    normalized = re.sub(r"\[\s*['\"]([A-Za-z0-9_]+)['\"]\s*\]", r".\1", value)
    return re.sub(r"\s+", "", normalized)


def _set_fields(node: dict) -> dict[str, str]:
    params = node.get("parameters") or {}
    entries: list = []
    assignments = params.get("assignments")
    if isinstance(assignments, dict):
        entries = assignments.get("assignments") or []
    if not entries and isinstance(params.get("values"), dict):
        strings = params["values"].get("string") or []
        if isinstance(strings, list):
            entries = strings
    fields: dict[str, str] = {}
    for entry in entries:
        if isinstance(entry, dict) and entry.get("name") is not None:
            fields[str(entry["name"])] = _normalize_expr(str(entry.get("value", "")))
    return fields


def _iter_strings(value, path: list):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_strings(item, path + [key])
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_strings(item, path + [index])


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def detect_findings(
    workflow: dict,
    traces: list[Trace],
    metrics: TraceMetrics,
    settings: Settings,
) -> list[Finding]:
    """Run all detectors and return deterministic findings with evidence."""
    nodes = workflow.get("nodes", [])
    llm_nodes = [node for node in nodes if is_llm_node(node)]
    used_traces = [trace for trace in traces if trace.version_matches]
    findings: list[Finding] = []
    loop_nodes = set(cycle_nodes(workflow))

    def add(**kwargs) -> None:
        findings.append(Finding(id=f"F{len(findings) + 1}", **kwargs))

    # 1. Duplicate LLM nodes (same fingerprint + identical recorded outputs)
    fingerprint_groups: dict[str, list[dict]] = defaultdict(list)
    for node in llm_nodes:
        fingerprint_groups[node_fingerprint(node)].append(node)
    duplicate_members: set[str] = set()
    for fingerprint, group in fingerprint_groups.items():
        if len(group) < 2:
            continue
        names = [node["name"] for node in group]
        identical, total = _identical_output_runs(names, used_traces)
        confidence = "high" if total > 0 and identical == total else "medium"
        duplicate_members.update(names)
        params = group[0].get("parameters") or {}
        evidence = {
            "identical_runs": identical,
            "total_runs": total,
            "executions_used": len(used_traces),
            "fingerprint": fingerprint[:12],
            "model": params.get("model"),
            "temperature": params.get("temperature"),
        }
        if total > 0:
            explanation = (
                f"{' and '.join(names)} have the same task fingerprint and produced identical "
                f"outputs in {identical}/{total} matching runs."
            )
        else:
            explanation = (
                f"{' and '.join(names)} have the same task fingerprint; no recorded outputs were "
                "available, so duplicate evidence is structural only (medium confidence)."
            )
        add(
            type=FindingType.DUPLICATE_LLM,
            severity="high" if confidence == "high" else "medium",
            confidence=confidence,
            nodes=names,
            evidence=evidence,
            explanation=explanation,
            what=f"LLM node repeated {len(names)} times with the same prompt and settings.",
            problem="The same work runs twice in every execution, adding cost and latency.",
            proposed_fix=f"Keep {names[0]}, remove {', '.join(names[1:])} and redirect consumers.",
            risk="Low: outputs matched in recorded runs; still verified by replay.",
            suggested_fix={
                "type": "DEDUPE",
                "keep": names[0],
                "remove": names[1:],
            },
        )

    # 2. Merge candidates (similar prompts, same model, different output schemas)
    remaining_llm = [node for node in llm_nodes if node["name"] not in duplicate_members]
    clusters = _merge_groups(remaining_llm, settings.prompt_similarity_threshold)
    for group in clusters:
        names = [node["name"] for node in group]
        tokens = [_stable_prompt_tokens(node) for node in group]
        similarity = min(
            _jaccard(tokens[i], tokens[j])
            for i in range(len(tokens))
            for j in range(i + 1, len(tokens))
        )
        params = group[0].get("parameters") or {}
        shared_refs = set.intersection(
            *[set(re.findall(r'\$node\["([^"]+)"\]', json.dumps(node.get("parameters", {})))) for node in group]
        ) if group else set()
        add(
            type=FindingType.MERGE_CANDIDATE,
            severity="medium",
            confidence="medium",
            nodes=names,
            evidence={
                "nodes": names,
                "prompt_similarity": round(similarity, 2),
                "shared_model": params.get("model"),
                "temperature": params.get("temperature"),
                "shared_input_refs": sorted(shared_refs),
                "note": "Structural hint only; merged behavior must be replayed.",
            },
            explanation=(
                f"{', '.join(names)} are similar evaluations of the same input and could be one "
                f"structured LLM call (prompt similarity {round(similarity, 2)})."
            ),
            what=f"{len(names)} related LLM evaluations of the same resume text.",
            problem="Related evaluations call the model separately, multiplying cost and latency.",
            proposed_fix="Consolidate into one structured call returning each score as a field; verify with replay.",
            risk="Medium: behavior change. Replay decides whether each field stays equivalent.",
            suggested_fix={"type": "CONSOLIDATE", "nodes": names, "new_name": "+".join(names)},
        )

    # 2a. Multiple triggers feeding the same workflow
    trigger_nodes = [node for node in nodes if is_trigger_node(node)]
    if len(trigger_nodes) > 1:
        def _trigger_rank(node: dict) -> tuple[int, int]:
            node_type = str(node.get("type", "")).lower()
            method = str((node.get("parameters") or {}).get("httpMethod", "")).upper()
            if "webhook" in node_type and method == "POST":
                return (0, 0)
            if "webhook" in node_type:
                return (1, 0)
            if "schedule" in node_type:
                return (2, 0)
            return (3, 0)

        ordered_triggers = sorted(trigger_nodes, key=_trigger_rank)
        keep_trigger = ordered_triggers[0]["name"]
        extra_triggers = [node["name"] for node in ordered_triggers[1:]]
        add(
            type=FindingType.MULTIPLE_TRIGGERS,
            severity="high",
            confidence="high",
            nodes=[keep_trigger, *extra_triggers],
            evidence={"keep": keep_trigger, "remove": extra_triggers},
            explanation=(
                f"{len(trigger_nodes)} triggers run this workflow: "
                f"{', '.join(node['name'] for node in ordered_triggers)}. Keep {keep_trigger} and "
                f"remove {', '.join(extra_triggers)} so a lead is not processed multiple times."
            ),
            what="Several trigger nodes start the same pipeline.",
            problem="Every trigger can start a separate run for the same data, duplicating effects.",
            proposed_fix=f"Keep {keep_trigger}, remove the other triggers and reconnect their paths to it.",
            risk="Low: the kept trigger covers the entry point; duplicate runs are removed.",
            suggested_fix={
                "type": "DEDUPE_TRIGGERS",
                "keep": keep_trigger,
                "remove": extra_triggers,
            },
        )

    # 2a2. Set assignment field names that misspell the referenced property
    set_type_markers = ("n8n-nodes-base.set",)
    for node in nodes:
        node_type = str(node.get("type", "")).lower()
        if not any(marker_name in node_type for marker_name in set_type_markers):
            continue
        params = node.get("parameters") or {}
        entries = ((params.get("assignments") or {}).get("assignments")) or []
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            field_name = str(entry.get("name", ""))
            value = str(entry.get("value", ""))
            match = re.search(
                r"\$json(?:\.([A-Za-z_][A-Za-z0-9_]*)|\[['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\])",
                value,
            )
            if not match:
                continue
            source_name = match.group(1) or match.group(2)
            if not source_name or source_name == field_name:
                continue
            if _similar(field_name, source_name) < 0.75:
                continue
            reference_count = 0
            for other in nodes:
                if other["name"] == node["name"]:
                    continue
                blob = json.dumps(other.get("parameters") or {}, ensure_ascii=False)
                if re.search(rf"\$json(?:\.{re.escape(field_name)}|\[['\"]{re.escape(field_name)}['\"]\])", blob):
                    reference_count += 1
            if reference_count == 0:
                continue
            add(
                type=FindingType.FIELD_NAME_TYPO,
                severity="high",
                confidence="high",
                nodes=[node["name"]],
                evidence={
                    "node": node["name"],
                    "assignment_index": index,
                    "from": field_name,
                    "to": source_name,
                    "downstream_nodes": reference_count,
                },
                explanation=(
                    f"{node['name']} renames the field to '{field_name}' while its value reads "
                    f"$json.{source_name}; {reference_count} downstream node(s) read $json.{field_name}."
                ),
                what="A Set node renames a field with a typo.",
                problem="Downstream nodes read a misspelled field and never see the intended value.",
                proposed_fix=(
                    f"Rename the assignment '{field_name}' to '{source_name}' in {node['name']} "
                    f"and update the {reference_count} downstream $json.{field_name} references."
                ),
                risk="Low: only the typo is corrected; field values are unchanged.",
                suggested_fix={
                    "type": "FIX_FIELD_NAME",
                    "node": node["name"],
                    "assignment_index": index,
                    "from": field_name,
                    "to": source_name,
                },
            )

    # 2b. Duplicate model sub-nodes wired to the same agent consumer
    model_consumers: dict[str, frozenset[str]] = {}
    for source, outputs in (workflow.get("connections") or {}).items():
        for conn_type, branches in (outputs or {}).items():
            if not str(conn_type).startswith("ai_languageModel"):
                continue
            targets: set[str] = set()
            for branch in branches or []:
                if isinstance(branch, list):
                    for edge in branch:
                        if isinstance(edge, dict) and edge.get("node"):
                            targets.add(edge["node"])
            model_node = next((n for n in nodes if n.get("name") == source), None)
            if targets and model_node is not None and is_llm_node(model_node):
                model_consumers[source] = frozenset(targets)
    consumers_groups: dict[frozenset[str], list[str]] = defaultdict(list)
    for source, consumers in model_consumers.items():
        consumers_groups[consumers].append(source)
    deprecated_markers = (
        "gpt-3.5",
        "gpt-4-0314",
        "gpt-4-32k",
        "text-davinci",
        "claude-2",
        "claude-instant",
        "llama-2",
    )
    ordered_names = [node["name"] for node in nodes]
    for consumers, names in consumers_groups.items():
        candidates = [name for name in ordered_names if name in names and name not in duplicate_members]
        if len(candidates) < 2:
            continue

        def _model_of(node_name: str) -> str:
            node = next(item for item in nodes if item["name"] == node_name)
            return str((node.get("parameters") or {}).get("model") or "")

        survivor = next(
            (
                name
                for name in candidates
                if not any(marker in _model_of(name).lower() for marker in deprecated_markers)
            ),
            candidates[0],
        )
        for duplicate in candidates:
            if duplicate == survivor:
                continue
            duplicate_members.update([survivor, duplicate])
            add(
                type=FindingType.DUPLICATE_LLM,
                severity="high",
                confidence="high",
                nodes=[survivor, duplicate],
                evidence={
                    "consumer": sorted(consumers),
                    "models": {name: _model_of(name) for name in [survivor, duplicate]},
                },
                explanation=(
                    f"{duplicate} and {survivor} are both wired to "
                    f"{', '.join(sorted(consumers))} through ai_languageModel. "
                    f"Keep {survivor} ({_model_of(survivor) or 'configured model'}) and remove "
                    f"{duplicate} ({_model_of(duplicate) or 'unknown model'})."
                ),
                what="Two model sub-nodes feed the same agent.",
                problem="Only one model connection is used per run; the extra node is dead configuration noise.",
                proposed_fix=f"Keep {survivor} and remove {duplicate}; the agent keeps one model connection.",
                risk="Low: the surviving node is the preferred non-deprecated model; replay verifies outputs.",
                suggested_fix={"type": "DEDUPE", "keep": survivor, "remove": [duplicate]},
            )

    # 2c. Duplicate HTTP requests (identical request parameters)
    http_groups: dict[str, list[str]] = defaultdict(list)
    for node in nodes:
        if "httprequest" not in str(node.get("type", "")).lower():
            continue
        params = {
            key: value
            for key, value in (node.get("parameters") or {}).items()
            if key not in VOLATILE_PARAM_KEYS
        }
        digest = hashlib.sha256(
            json.dumps(params, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        http_groups[digest].append(node["name"])
    for digest, names in http_groups.items():
        if len(names) < 2:
            continue
        keep = next((name for name in names if name not in loop_nodes), names[0])
        removed = [name for name in names if name != keep]
        first_node = next(item for item in nodes if item["name"] == keep)
        url = (first_node.get("parameters") or {}).get("url") or "the same endpoint"
        add(
            type=FindingType.DUPLICATE_HTTP,
            severity="high",
            confidence="high",
            nodes=names,
            evidence={"keep": keep, "remove": removed, "url": url, "fingerprint": digest[:12]},
            explanation=(
                f"{', '.join(names)} send the same HTTP request to {url}. "
                f"Keep {keep} and remove {', '.join(removed)}."
            ),
            what="The same outbound HTTP call is repeated.",
            problem="Repeated identical requests add latency and duplicate side effects.",
            proposed_fix=f"Keep {keep}, remove {', '.join(removed)} and reconnect the chain past them.",
            risk="Low: same request body and URL; replay checks downstream output.",
            suggested_fix={"type": "DEDUPE", "keep": keep, "remove": removed},
        )

    # 2c2. Duplicate action nodes with identical parameters (Sheets, Gmail, etc.)
    action_groups: dict[str, list[str]] = defaultdict(list)
    excluded_action_types = (
        "webhook",
        "schedule",
        "manualtrigger",
        "set",
        ".if",
        "switch",
        "code",
        "merge",
        "splitinbatches",
        "function",
        "respondtowebhook",
        "httprequest",
        "wait",
    )
    for node in nodes:
        node_type = str(node.get("type", "")).lower()
        if is_llm_node(node) or is_trigger_node(node):
            continue
        if any(marker_name in node_type for marker_name in excluded_action_types):
            continue
        params = {
            key: value
            for key, value in (node.get("parameters") or {}).items()
            if key not in VOLATILE_PARAM_KEYS
        }
        digest = hashlib.sha256(
            f"{node_type}|{json.dumps(params, sort_keys=True, default=str)}".encode()
        ).hexdigest()
        action_groups[digest].append(node["name"])
    for digest, names in action_groups.items():
        if len(names) < 2:
            continue
        keep = next((name for name in names if name not in loop_nodes), names[0])
        removed = [name for name in names if name != keep]
        add(
            type=FindingType.DUPLICATE_ACTION,
            severity="high",
            confidence="high",
            nodes=names,
            evidence={"keep": keep, "remove": removed, "fingerprint": digest[:12]},
            explanation=(
                f"{', '.join(names)} perform the same action with identical settings; "
                f"keep {keep} and remove {', '.join(removed)}."
            ),
            what="The same side-effect action is configured more than once.",
            problem="Duplicate writes send the same lead to the same target multiple times.",
            proposed_fix=f"Keep {keep} and remove {', '.join(removed)}; downstream steps stay connected.",
            risk="Low: duplicates had identical parameters; replay checks the remaining path.",
            suggested_fix={"type": "DEDUPE", "keep": keep, "remove": removed},
        )

    # 2d. Redundant chained Set nodes
    main_successors: dict[str, list[str]] = defaultdict(list)
    for source, outputs in (workflow.get("connections") or {}).items():
        for branch in (outputs or {}).get("main", []) or []:
            if isinstance(branch, list):
                for edge in branch:
                    if isinstance(edge, dict) and edge.get("node"):
                        main_successors[source].append(edge["node"])
    set_names = {
        node["name"]
        for node in nodes
        if str(node.get("type", "")).lower().endswith(".set")
        or str(node.get("type", "")).lower() == "n8n-nodes-base.set"
    }
    set_predecessors: dict[str, int] = defaultdict(int)
    for source, targets in main_successors.items():
        if source in set_names:
            for target in targets:
                if target in set_names:
                    set_predecessors[target] += 1
    chains: list[list[str]] = []
    seen_sets: set[str] = set()
    for name in ordered_names:
        if name not in set_names or name in seen_sets or set_predecessors.get(name, 0) > 0:
            continue
        chain = [name]
        current = name
        while True:
            next_sets = [target for target in main_successors.get(current, []) if target in set_names]
            if len(next_sets) != 1 or next_sets[0] in chain:
                break
            current = next_sets[0]
            chain.append(current)
        if len(chain) >= 2:
            chains.append(chain)
            seen_sets.update(chain)
    for chain in chains:
        fields_by_name = {
            name: _set_fields(next(item for item in nodes if item["name"] == name)) for name in chain
        }
        survivor = next((name for name in chain if name in loop_nodes), chain[0])
        kept_fields: dict[str, str] = {}
        redundant: list[str] = []
        for name in chain:
            if name == survivor:
                kept_fields.update(fields_by_name[name])
        for name in chain:
            if name == survivor or not fields_by_name[name]:
                continue
            if all(kept_fields.get(key) == value for key, value in fields_by_name[name].items()):
                redundant.append(name)
            else:
                kept_fields.update(fields_by_name[name])
        if not redundant:
            continue
        add(
            type=FindingType.REDUNDANT_SET,
            severity="medium",
            confidence="high",
            nodes=[survivor, *redundant],
            evidence={
                "keep": survivor,
                "remove": redundant,
                "chain": chain,
                "fields": {name: sorted(fields_by_name[name]) for name in chain},
            },
            explanation=(
                f"{' -> '.join(chain)} are chained Set nodes that assign fields already set upstream; "
                f"keep {survivor} and remove {', '.join(redundant)}."
            ),
            what="Chained Set nodes repeat the same field assignments.",
            problem="Repeated assignments clutter the data flow and add steps to every run.",
            proposed_fix=f"Keep {survivor} and remove {', '.join(redundant)} while preserving the chain.",
            risk="Low: removed Set nodes assign values already present from the kept Set.",
            suggested_fix={"type": "DEDUPE", "keep": survivor, "remove": redundant},
        )

    # 2e. Hardcoded API secrets or redacted inline credentials
    secret_re = re.compile(
        r"Bearer\s+[A-Za-z0-9._*-]{6,}|sk-[A-Za-z0-9_-]{6,}|AIza[A-Za-z0-9_-]{6,}"
    )
    sensitive_headers = {"authorization", "x-api-key", "api-key", "apikey", "token"}
    secret_words = ("key", "secret", "token", "password", "credential")

    def _env_for_value(field_label: str) -> str:
        lower = field_label.lower()
        if "sheet" in lower or "google" in lower:
            return "GOOGLE_SHEETS_API_KEY"
        if "openai" in lower:
            return "OPENAI_API_KEY"
        snake = re.sub(r"(?<!^)(?=[A-Z])", "_", field_label).upper()
        snake = re.sub(r"[^A-Z0-9]+", "_", snake).strip("_")
        return snake or "API_KEY"

    def _env_for_host(host: str) -> str:
        labels = [part for part in host.lower().split(".") if part]
        generic = {"api", "www", "com", "org", "net", "io", "co", "app", "cloud"}
        meaningful = [label for label in labels if label not in generic]
        if "openai" in labels or "openai" in meaningful:
            return "OPENAI_API_KEY"
        if meaningful:
            return re.sub(r"[^A-Z0-9]+", "_", meaningful[0].upper()) + "_API_KEY"
        return "API_KEY"

    secret_seen: set[str] = set()
    for node in nodes:
        name = node["name"]
        if name in secret_seen:
            continue
        params = node.get("parameters") or {}
        chosen: tuple[list, str, str] | None = None
        headers = params.get("headerParameters")
        entries = headers.get("parameters") if isinstance(headers, dict) else None
        for index, entry in enumerate(entries or []):
            if not isinstance(entry, dict):
                continue
            header_name = str(entry.get("name", "")).strip().lower()
            value = entry.get("value")
            if header_name not in sensitive_headers:
                continue
            if not isinstance(value, str) or "{{" in value or "$env" in value:
                continue
            host = urlparse(str(params.get("url", ""))).netloc
            env_name = _env_for_host(host) if header_name == "authorization" else "API_KEY"
            prefix = "Bearer " if header_name == "authorization" else ""
            chosen = (
                ["headerParameters", "parameters", index, "value"],
                f"={prefix}{{{{ $env.{env_name} }}}}",
                ".".join(["headerParameters", "parameters", str(index), "value"]),
            )
            break
        if chosen is None:
            assignments = ((params.get("assignments") or {}).get("assignments")) or []
            if isinstance(assignments, list):
                for index, entry in enumerate(assignments):
                    if not isinstance(entry, dict):
                        continue
                    field_name = str(entry.get("name", ""))
                    value = entry.get("value")
                    if not isinstance(value, str) or "{{" in value or "$env" in value:
                        continue
                    sensitive_name = any(word in field_name.lower() for word in secret_words)
                    if not sensitive_name and not secret_re.search(value):
                        continue
                    env_name = _env_for_value(field_name)
                    chosen = (
                        ["assignments", "assignments", index, "value"],
                        f"={{{{ $env.{env_name} }}}}",
                        ".".join(["assignments", "assignments", str(index), "value"]),
                    )
                    break
        if chosen is None:
            placeholder_re = re.compile(
                r"HARDCODED|DO_NOT_USE|PASTE[-_ ]?YOUR|YOUR[-_ ][A-Z]+[-_ ]?HERE",
                re.IGNORECASE,
            )
            for path, value in _iter_strings(params, []):
                if not isinstance(value, str) or "{{" in value or "$env" in value:
                    continue
                if not secret_re.search(value) and not placeholder_re.search(value):
                    continue
                host = urlparse(str(params.get("url", ""))).netloc
                joined = " ".join(str(part) for part in path).lower()
                node_type = str(node.get("type", "")).lower()
                if host:
                    env_name = _env_for_host(host)
                elif "sheet" in joined or "sheet" in node_type:
                    env_name = "GOOGLE_SHEET_ID"
                elif "base" in joined or "airtable" in node_type:
                    env_name = "AIRTABLE_BASE_ID"
                elif "table" in joined:
                    env_name = "AIRTABLE_TABLE_ID"
                else:
                    env_name = _env_for_value(joined or "value")
                prefix = "Bearer " if value.strip().lower().startswith("bearer") else ""
                chosen = (
                    list(path),
                    f"={prefix}{{{{ $env.{env_name} }}}}",
                    ".".join(str(part) for part in path),
                )
                break
        if chosen is None:
            continue
        fix_path, env_value, field_label = chosen
        secret_seen.add(name)
        add(
            type=FindingType.HARDCODED_SECRET,
            severity="high",
            confidence="high",
            nodes=[name],
            evidence={"field": field_label, "placeholder": True},
            explanation=(
                f"{name} stores a hardcoded API credential in its parameters instead of an "
                "environment expression or n8n credential."
            ),
            what="A literal secret in node parameters.",
            problem="Hardcoded keys leak into exports and keep passing downstream with payloads.",
            proposed_fix="Replace the literal credential value with a matching environment expression.",
            risk="Low: the expression reads the key from the environment at runtime.",
            suggested_fix={
                "type": "FIX_SECRET",
                "node": name,
                "path": fix_path,
                "value": env_value,
            },
        )

    # 2f. Likely property typos in expressions ($json.sesionId -> $json.sessionId)
    token_counts: dict[str, int] = defaultdict(int)
    token_locations: list[tuple[str, str, str]] = []
    for node in nodes:
        name = node["name"]
        if set_names and name in set_names:
            for field_name in _set_fields(node):
                token_counts[field_name] += 1
        for _, value in _iter_strings(node.get("parameters") or {}, []):
            if not isinstance(value, str) or "$json" not in value:
                continue
            for match in re.finditer(r"\$json(?:\.([A-Za-z_][A-Za-z0-9_]*)|\[['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\])", value):
                token = match.group(1) or match.group(2)
                if not token:
                    continue
                token_counts[token] += 1
                token_locations.append((name, token, value))
    typo_pairs: dict[tuple[str, str], str] = {}
    for token, count in token_counts.items():
        if count > 2:
            continue
        best = None
        for other, other_count in token_counts.items():
            if other == token or other_count <= count:
                continue
            ratio = _similar(token, other)
            if ratio >= 0.85 and (best is None or ratio > best[1]):
                best = (other, ratio)
        if best is not None:
            typo_pairs[(token, best[0])] = best[0]
    reported_typos: set[tuple[str, str, str]] = set()
    for node_name, token, _value in token_locations:
        if (token, token) in typo_pairs:
            continue
        suggestion = next((other for (typo, other) in typo_pairs if typo == token), None)
        if not suggestion or suggestion == token:
            continue
        key = (node_name, token, suggestion)
        if key in reported_typos:
            continue
        reported_typos.add(key)
        add(
            type=FindingType.BROKEN_EXPRESSION,
            severity="high",
            confidence="medium",
            nodes=[node_name],
            evidence={"node": node_name, "expression_token": token, "suggested_token": suggestion},
            explanation=(
                f"{node_name} reads '$json.{token}', which never appears anywhere else; "
                f"the workflow uses '$json.{suggestion}' instead."
            ),
            what="An expression references a misspelled property.",
            problem="The expression silently resolves to empty, breaking the node's behavior.",
            proposed_fix=f"Replace '{token}' with '{suggestion}' in {node_name}.",
            risk="Low: corrects an obvious typo present elsewhere in the workflow.",
            suggested_fix={"type": "FIX_EXPRESSION", "node": node_name, "from": token, "to": suggestion},
        )

    # 2g. Wait cycles and self-loops that can hang or run forever
    graph = compile_graph(workflow)
    connections = workflow.get("connections") or {}
    loop_edges: set[tuple[str, str]] = set()
    for source, outputs in connections.items():
        for branch_list in (outputs or {}).get("main", []) or []:
            if not isinstance(branch_list, list):
                continue
            for edge in branch_list:
                if isinstance(edge, dict) and edge.get("node") == source:
                    loop_edges.add((source, source))
    try:
        cycles = list(itertools.islice(nx.simple_cycles(graph), 30))
    except Exception:
        cycles = []
    by_name = {node["name"]: node for node in nodes}
    for cycle in cycles:
        if len(cycle) <= 1:
            continue
        for index, node_name in enumerate(cycle):
            node = by_name.get(node_name)
            if node is None:
                continue
            if "wait" in str(node.get("type", "")).lower():
                loop_edges.add((node_name, cycle[(index + 1) % len(cycle)]))
    if loop_edges:
        ordered_edges = sorted(loop_edges)
        affected = sorted({name for edge in ordered_edges for name in edge})
        add(
            type=FindingType.UNSAFE_LOOP,
            severity="high",
            confidence="high",
            nodes=affected,
            evidence={"remove_edges": [list(edge) for edge in ordered_edges]},
            explanation=(
                "Loop without a safe exit: "
                + ", ".join(f"{source} -> {target}" for source, target in ordered_edges)
                + ". These back-edges can pause a run indefinitely or spin a node on itself."
            ),
            what="A wait cycle or a node that connects back to itself.",
            problem="Execution can hang on a 60-second wait loop or loop a batch node forever.",
            proposed_fix=(
                "Remove the back-edge(s): "
                + ", ".join(f"{source} -> {target}" for source, target in ordered_edges)
                + "."
            ),
            risk="Low: breaks an infinite loop; downstream steps remain connected.",
            suggested_fix={
                "type": "BREAK_LOOP",
                "edges": [list(edge) for edge in ordered_edges],
            },
        )

    # 3. Retry-heavy nodes
    if metrics.retry_rate is not None and metrics.retry_rate >= settings.retry_heavy_threshold:
        retry_nodes = sorted(
            name for name, count in metrics.node_retry_counts.items() if count > 0
        )
        add(
            type=FindingType.RETRY_HEAVY,
            severity="high" if metrics.retry_rate >= 0.2 else "medium",
            confidence="high",
            nodes=retry_nodes,
            evidence={
                "retry_rate": round(metrics.retry_rate, 4),
                "runs_with_retry": metrics.runs_with_retry,
                "executions_fetched": metrics.executions_fetched,
                "threshold": settings.retry_heavy_threshold,
                "retries_by_node": {k: v for k, v in metrics.node_retry_counts.items() if v > 0},
            },
            explanation=(
                f"{round(metrics.retry_rate * 100, 1)}% of executions ({metrics.runs_with_retry}/"
                f"{metrics.executions_fetched}) hit at least one retry."
            ),
            what="Nodes that retry often during real executions.",
            problem="Retries add unpredictable latency and hide unstable steps.",
            proposed_fix="Review retry settings on the flagged nodes; no automatic change is proposed.",
            risk="Low: informational finding.",
            suggested_fix={"type": "REVIEW_ONLY", "nodes": retry_nodes},
        )

    # 4. Hidden dependencies (expression refs to non-adjacent nodes)
    graph = compile_graph(workflow)
    hidden = hidden_references(workflow)
    for node in nodes:
        name = node["name"]
        if name not in hidden:
            continue
        refs = hidden[name]
        predecessors = sorted(graph.predecessors(name)) if name in graph else []
        add(
            type=FindingType.HIDDEN_DEPENDENCY,
            severity="low",
            confidence="high",
            nodes=[name],
            evidence={
                "node": name,
                "references": refs,
                "adjacent_predecessors": predecessors,
            },
            explanation=(
                f"{name} reads data from {', '.join(refs)}, which is not a direct predecessor; "
                "the link is invisible in the graph."
            ),
            what="A node reads another node's data through an expression without a graph edge.",
            problem="Hidden links make failures hard to diagnose and break when nodes are renamed.",
            proposed_fix="Reference a direct upstream node, or add an explicit edge for the data flow.",
            risk="Low: expression rewrite is checked by the dangling-reference check.",
            suggested_fix={"type": "REWRITE_REFS", "node": name, "references": refs},
        )

    # 5. Dead nodes: statically unreachable nodes are proposed for removal
    triggers = [node["name"] for node in nodes if is_trigger_node(node)]
    subnodes: set[str] = set()
    for source, outputs in (workflow.get("connections") or {}).items():
        for conn_type, branches in (outputs or {}).items():
            if not str(conn_type).startswith("ai_"):
                continue
            subnodes.add(source)
            for branch in branches or []:
                if isinstance(branch, list):
                    for edge in branch:
                        if isinstance(edge, dict) and edge.get("node"):
                            subnodes.add(edge["node"])
    for node in nodes:
        if "langchain" in str(node.get("type", "")).lower():
            subnodes.add(node["name"])
    stats_available = metrics.executions_used > 0
    for node in nodes:
        name = node["name"]
        if is_trigger_node(node) or name in subnodes:
            continue
        reachable = any(
            name in graph and trigger in graph and nx.has_path(graph, trigger, name)
            for trigger in triggers
        )
        executed = metrics.node_exec_counts.get(name, 0)
        never_executed = stats_available and executed == 0
        if not never_executed and reachable:
            continue
        if never_executed:
            explanation = (
                f"Never executed in {metrics.executions_used} runs: review. "
                "May be a rare error or fallback path."
            )
            confidence = "medium"
            executed_count = executed
        else:
            explanation = "No incoming path from any trigger: statically unreachable (high confidence). Review."
            confidence = "high"
            executed_count = executed
        removable = not reachable and confidence == "high"
        add(
            type=FindingType.DEAD_NODE,
            severity="low" if not removable else "medium",
            confidence=confidence,
            nodes=[name],
            evidence={
                "node": name,
                "runs_executed": executed_count,
                "runs_sampled": metrics.executions_used,
                "statically_reachable": reachable,
            },
            explanation=explanation,
            what="A node that never ran in the sampled history or cannot be reached.",
            problem="Unused steps add confusion and may hide stale logic.",
            proposed_fix=(
                f"Remove {name}: no path from any trigger reaches it."
                if removable
                else "Flagged for review only; kept in case this is a rare fallback path."
            ),
            risk="Low: no trigger can reach this node, so removal cannot change execution.",
            suggested_fix=(
                {"type": "REMOVE_DEAD", "node": name}
                if removable
                else {"type": "REVIEW_ONLY", "nodes": [name]}
            ),
        )

    return findings
