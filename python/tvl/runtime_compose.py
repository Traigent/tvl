"""Compose runtime declarations and organisation floors by tightening contracts."""

from __future__ import annotations

import copy
import re
from tvl.canonical import (
    APPROVAL_BY_RANK,
    APPROVAL_ORDER,
    DEPLOY_BY_RANK,
    DEPLOY_ORDER,
    RuntimeClosedError,
    SEVERITY_BY_RANK,
    SEVERITY_ORDER,
    canonical_json_digest,
    canonical_json_str,
    canonical_guards,
    to_fraction,
)
from tvl.lints import _monitor_effective_key, _requirement_identity, lint_module, lint_pack
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple


def _tighter(first: Any, second: Any, *, smaller: bool) -> Any:
    """The tighter of two numbers: the smaller (or the larger) by exact value, returned as the value that was written.

    A number is never re-read through binary64: an integer stays that integer, and a decimal keeps the text it was
    read from. Equal values of different spelling give one answer whatever the argument order.
    """
    a, b = to_fraction(first), to_fraction(second)
    if a == b:
        return copy.deepcopy(min((first, second), key=lambda v: (type(v).__name__, str(v))))
    return copy.deepcopy(first if (a < b) == smaller else second)


_OBLIGATION_KINDS = {"recovery_time", "evidence_liveness"}


def _with_backend_defaults(mon: Mapping[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(dict(mon))
    if out.get("profile") != "backend_v1":
        return out
    ev = dict(out.get("evidence") or {})
    ev.setdefault("deployment_environment", "production")
    ev.setdefault("attribution", "agent_key_exact_v1")
    ev.setdefault("resolution", "terminal_status_v1")
    ev.setdefault("sampling", "unverified")
    out["evidence"] = ev

    win = dict(out.get("window") or {})
    win.setdefault("tumbling_hours", 6)
    win.setdefault("grace_minutes", 30)
    out["window"] = win

    dec = dict(out.get("decision") or {})
    dec.setdefault("model", "iid_bernoulli_within_window_v1")
    dec.setdefault("confidence", 0.95)
    dec.setdefault("false_alarm_budget", 0.05)
    dec.setdefault("horizon_days", 30)
    dec.setdefault("min_samples", 200)
    dec.setdefault("max_unresolved_fraction", 0.05)
    out["decision"] = dec

    ep = dict(out.get("episode") or {})
    ep.setdefault("closure_windows", 2)
    ep.setdefault("closure_max_age_hours", 24)
    out["episode"] = ep
    return out


def _with_monitor_defaults(mon: Mapping[str, Any]) -> Dict[str, Any]:
    """Fill only the defaults allowed for this monitor's role (§4.5–§4.6)."""
    out = _with_backend_defaults(mon)
    evidence = dict(out.get("evidence") or {})
    decision = dict(out.get("decision") or {})
    primary_or_burn = out.get("phase") == "runtime" and evidence.get("source") in {
        "customer_side", "backend_trace_metadata",
    }
    promotion = out.get("phase") == "promotion"
    if primary_or_burn:
        evidence.setdefault("deployment_environment", "production")
        evidence.setdefault("attribution", "agent_key_exact_v1")
        if decision.get("method") not in {"exact_count_v1", "exact_aggregate_v1"}:
            decision.setdefault("model", "iid_bernoulli_within_window_v1")
    if primary_or_burn or promotion:
        evidence.setdefault("resolution", "terminal_status_v1")
    # exact_aggregate_v1 forbids min_samples (RFC 0005 §2.3): no default is filled.
    if promotion or (primary_or_burn and decision.get("method") == "exact_count_v1"):
        decision.setdefault("min_samples", 1)
    if promotion and decision.get("method") == "clopper_pearson_rational_v2":
        decision.setdefault("max_unresolved_fraction", 0)
    out["evidence"] = evidence
    out["decision"] = decision
    return out


def _monitors_immutable_equal(m1_raw: Mapping[str, Any], m2_raw: Mapping[str, Any]) -> bool:
    m1 = _with_monitor_defaults(m1_raw)
    m2 = _with_monitor_defaults(m2_raw)
    if m1.get("requirement") != m2.get("requirement"):
        return False
    if m1.get("phase") != m2.get("phase") or m1.get("profile") != m2.get("profile"):
        return False
    ev1, ev2 = m1.get("evidence") or {}, m2.get("evidence") or {}
    if ev1.get("source") != ev2.get("source"):
        return False
    env1 = str(ev1.get("deployment_environment", "production")).strip().lower()
    env2 = str(ev2.get("deployment_environment", "production")).strip().lower()
    if env1 != env2:
        return False
    if ev1.get("attribution", "agent_key_exact_v1") != ev2.get("attribution", "agent_key_exact_v1"):
        return False
    if ev1.get("resolution", "terminal_status_v1") != ev2.get("resolution", "terminal_status_v1"):
        return False
    s1, s2 = ev1.get("sampling"), ev2.get("sampling")
    if isinstance(s1, Mapping) and isinstance(s2, Mapping):
        if s1.get("mode") != s2.get("mode") or to_fraction(s1.get("rate")) != to_fraction(s2.get("rate")):
            return False
    elif s1 != s2:
        return False
    d1, d2 = m1.get("decision") or {}, m2.get("decision") or {}
    if d1.get("method") != d2.get("method"):
        return False
    if d1.get("model", "iid_bernoulli_within_window_v1") != d2.get("model", "iid_bernoulli_within_window_v1"):
        return False
    tf1 = to_fraction(d1["threshold_factor"]) if "threshold_factor" in d1 else None
    tf2 = to_fraction(d2["threshold_factor"]) if "threshold_factor" in d2 else None
    if tf1 != tf2:
        return False
    if bool(m1.get("single_producer", False)) != bool(m2.get("single_producer", False)):
        return False
    if (m1.get("limits") or None) != (m2.get("limits") or None):
        return False
    return True


def _schedules_equal(m1_raw: Mapping[str, Any], m2_raw: Mapping[str, Any]) -> bool:
    m1 = _with_monitor_defaults(m1_raw)
    m2 = _with_monitor_defaults(m2_raw)
    w1, w2 = m1.get("window") or {}, m2.get("window") or {}
    d1, d2 = m1.get("decision") or {}, m2.get("decision") or {}
    if w1.get("tumbling_hours") != w2.get("tumbling_hours"):
        return False
    if w1.get("grace_minutes") != w2.get("grace_minutes"):
        return False
    if d1.get("horizon_days") != d2.get("horizon_days"):
        return False
    b1 = to_fraction(d1["false_alarm_budget"]) if "false_alarm_budget" in d1 else None
    b2 = to_fraction(d2["false_alarm_budget"]) if "false_alarm_budget" in d2 else None
    return b1 == b2


def _merge_rules(
    base_rules: Sequence[Mapping[str, Any]],
    over_rules: Sequence[Mapping[str, Any]],
    *,
    is_meet: bool,
    base_is_pack: bool = False,
    path: Sequence[Any] = ("responses",),
) -> List[Dict[str, Any]]:
    over_by_id = {str(r["id"]): dict(r) for r in over_rules if isinstance(r, Mapping) and "id" in r}
    result: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for rule_idx, br in enumerate(base_rules):
        rule_path = [*path, "rules", rule_idx]
        rid = str(br["id"])
        seen_ids.add(rid)
        if rid not in over_by_id:
            if not is_meet:
                raise RuntimeClosedError("runtime_overlay_weakens", path=rule_path)
            r_copy = copy.deepcopy(dict(br))
            if r_copy.get("do") == "notify":
                r_copy["severity"] = r_copy.get("severity", "critical")
            result.append(r_copy)
            continue

        orr = over_by_id[rid]
        rule_path = [*path, "rules", over_rules.index(orr)]
        for field in ("only_while", "unless"):
            if canonical_guards(br.get(field, [])) != canonical_guards(orr.get(field, [])):
                raise RuntimeClosedError("runtime_incompatible_replacement", path=[*rule_path, field])
        if ("rule" in br.get("trigger", {}) or "rule" in orr.get("trigger", {})) and br.get("trigger") != orr.get("trigger"):
            raise RuntimeClosedError("runtime_incompatible_replacement", path=[*rule_path, "trigger"])
        if br.get("persist") != orr.get("persist"):
            # Both persistence coordinates, and its presence, are immutable (RFC 0005 §2.5).
            raise RuntimeClosedError("runtime_incompatible_replacement", path=[*rule_path, "persist"])
        for key in ("trigger", "do", "target", "fallback", "on_check_error"):
            if orr.get(key) != br.get(key):
                raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, key])
        rf_b = to_fraction(br["rate_floor"]) if "rate_floor" in br else None
        rf_o = to_fraction(orr["rate_floor"]) if "rate_floor" in orr else None
        if rf_b != rf_o:
            raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "rate_floor"])

        action = str(br["do"])
        def_app = "none" if action in {"notify", "open_next_step", "block_action", "halt_unit"} else "human"
        app_b = APPROVAL_ORDER[str(br.get("approval", def_app))]
        app_o = APPROVAL_ORDER[str(orr.get("approval", def_app))]
        if not is_meet and app_o < app_b:
            raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "approval"])

        if br.get("repeat_after_hours") != orr.get("repeat_after_hours"):
            raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "repeat_after_hours"])
        mr_b = br.get("max_repeats")
        mr_o = orr.get("max_repeats")
        if mr_b is not None and (mr_o is None or int(mr_o) > int(mr_b)):
            if not is_meet:
                raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "max_repeats"])

        protects_b, protects_o = br.get("protects", []), orr.get("protects", [])
        for names in (protects_b, protects_o):
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                raise RuntimeClosedError("runtime_invalid_profile", path=[*rule_path, "protects"])
        if not is_meet and not set(protects_b) <= set(protects_o):
            raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "protects"])
        # `admit` widens the search domain (RFC 0011 section 2.5): no admission is narrower than any admission,
        # and admissions into different tvars are not comparable. A pack has no tvars, so it cannot state `admit`
        # and its silence restricts nothing.
        admit_b, admit_o = br.get("admit"), orr.get("admit")
        if admit_b is not None and admit_o is not None and admit_b != admit_o:
            raise RuntimeClosedError("runtime_incompatible_replacement", path=[*rule_path, "admit"])
        if not is_meet and not base_is_pack and admit_b is None and admit_o is not None:
            raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "admit"])

        merged = copy.deepcopy(orr)
        if is_meet:
            if "protects" in br or "protects" in orr:
                merged["protects"] = sorted({*protects_b, *protects_o})
            if not base_is_pack and (admit_b is None or admit_o is None):
                merged.pop("admit", None)
        for field in ("only_while", "unless"):
            if field in merged:
                merged[field] = canonical_guards(merged[field])
        if "approval" in br or "approval" in orr:
            merged["approval"] = APPROVAL_BY_RANK[max(app_b, app_o)]
        # An absent cap is unbounded, so a meet retains either finite cap.
        finite_caps = [int(cap) for cap in (mr_b, mr_o) if cap is not None]
        if finite_caps:
            merged["max_repeats"] = min(finite_caps)

        if action == "optimize":
            dep_b = DEPLOY_ORDER.get(str(br.get("deploy", "never")))
            dep_o = DEPLOY_ORDER.get(str(orr.get("deploy", "never")))
            if dep_b is None or dep_o is None:
                raise RuntimeClosedError("runtime_unknown_kind", path=[*rule_path, "deploy"])
            if not is_meet and dep_o < dep_b:
                raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "deploy"])
            if "deploy" in br or "deploy" in orr:
                merged["deploy"] = DEPLOY_BY_RANK[max(dep_b, dep_o)]

        if action == "notify":
            sev_b = SEVERITY_ORDER[str(br.get("severity", "critical"))]
            sev_o = SEVERITY_ORDER[str(orr.get("severity", "critical"))]
            if not is_meet and sev_o < sev_b:
                raise RuntimeClosedError("runtime_overlay_weakens", path=[*rule_path, "severity"])
            merged["severity"] = SEVERITY_BY_RANK[max(sev_b, sev_o)]

        result.append(merged)

    for orr in over_rules:
        rid = str(orr["id"])
        if rid not in seen_ids:
            r_copy = copy.deepcopy(dict(orr))
            if r_copy.get("do") == "notify":
                r_copy["severity"] = r_copy.get("severity", "critical")
            result.append(r_copy)

    return result


def _meet_requirement_pair(
    base_req: Mapping[str, Any],
    over_req: Mapping[str, Any],
    *,
    mode: str,  # "overlay" | "pack" | "meet"
    path: Sequence[Any] = ("requirements",),
) -> Dict[str, Any]:
    if _requirement_identity(dict(base_req)) != _requirement_identity(dict(over_req)):
        raise RuntimeClosedError("runtime_incompatible_replacement", path=path)
    weaken_code = "requirement_weaker_than_floor" if mode == "pack" else "runtime_overlay_weakens"
    merged = copy.deepcopy(dict(over_req))
    kind = base_req.get("kind")
    if kind == "rate_bound":
        if mode != "meet" and to_fraction(over_req["max_rate"]) > to_fraction(base_req["max_rate"]):
            raise RuntimeClosedError(weaken_code, path=[*path, "max_rate"])
        merged["max_rate"] = _tighter(base_req["max_rate"], over_req["max_rate"], smaller=True)
    elif kind == "aggregate_bound":
        # Identity fixes the direction; a lower lte or a higher gte is the tighter bound.
        direction = "lte" if "lte" in base_req["bound"] else "gte"
        b_b, b_o = to_fraction(base_req["bound"][direction]), to_fraction(over_req["bound"][direction])
        weaker = b_o > b_b if direction == "lte" else b_o < b_b
        if mode != "meet" and weaker:
            raise RuntimeClosedError(weaken_code, path=[*path, "bound", direction])
        merged["bound"] = {direction: _tighter(
            base_req["bound"][direction], over_req["bound"][direction], smaller=direction == "lte")}
    elif kind == "recovery_time":
        w_b = int(base_req["within_hours"])
        w_o = int(over_req["within_hours"])
        if mode != "meet" and w_o > w_b:
            raise RuntimeClosedError(weaken_code, path=[*path, "within_hours"])
        merged["within_hours"] = min(w_b, w_o)
    elif kind == "evidence_liveness":
        s_b = int(base_req["max_stale_windows"])
        s_o = int(over_req["max_stale_windows"])
        if mode != "meet" and s_o > s_b:
            raise RuntimeClosedError(weaken_code, path=[*path, "max_stale_windows"])
        merged["max_stale_windows"] = min(s_b, s_o)
    if mode == "meet":
        _meet_blocks_promotion(base_req, over_req, merged)
    elif base_req.get("blocks_promotion", True) is not False and over_req.get("blocks_promotion", True) is False:
        # RFC 0015 section 2.5: an overlay or a pack composition never stops a requirement blocking promotion.
        raise RuntimeClosedError(weaken_code, path=[*path, "blocks_promotion"])
    return merged


def _meet_blocks_promotion(first: Mapping[str, Any], second: Mapping[str, Any], merged: Dict[str, Any]) -> None:
    """A meet blocks promotion when either operand does (RFC 0015 section 2.5); an absent key means it blocks."""
    blocks = [req.get("blocks_promotion", True) is not False for req in (first, second)]
    explicit_true = [req.get("blocks_promotion") is True for req in (first, second)]
    if not any(blocks):
        merged["blocks_promotion"] = False
    elif any(explicit_true):
        merged["blocks_promotion"] = True
    else:
        merged.pop("blocks_promotion", None)


def _floor_label(
    kind: str,
    monitor_name: str,
    provenance: Sequence[Mapping[str, Any]],
    monitor: Optional[Mapping[str, Any]] = None,
) -> str:
    """Name a declaration for an error: its pack and monitor when the run composed it from a pack, else its kind."""
    if monitor is not None and monitor.get("applies_to") == "tenant_floor":
        return f"floor-only monitor '{monitor_name}' carried in the input document"
    for entry in provenance:
        if entry.get("monitor") == monitor_name:
            return f"monitor '{entry['pack_monitor']}' of pack '{entry['pack_module']}'"
    return f"{kind} monitor '{monitor_name}'"


#: The decision fields a floor fixes: on a monitor matched by a floor each must equal the floor's value or be omitted
#: (RFC 0015 section 2.5). Each maps to its error code and the reader that compares two written values exactly.
_FLOOR_FIELD_CODES = {
    "min_samples": "floor_min_samples_mismatch",
    "max_unresolved_fraction": "floor_max_unresolved_fraction_mismatch",
}
_FLOOR_FIELDS = tuple(_FLOOR_FIELD_CODES)


def _floor_field_value(
    field: str,
    d_b: Mapping[str, Any],
    d_o: Mapping[str, Any],
    *,
    path: Sequence[Any],
    floor_labels: Tuple[str, str],
    base_declared: Collection[str],
    over_declared: Collection[str],
    symmetric: bool,
) -> Any:
    """The value of a floor-fixed field on a matched monitor: the floor's, or the error naming both declarations.

    Which operand owns the floor is fixed by the call (a pack, or the base of an overlay), except in a meet where
    either side may carry it: then the result cannot depend on operand order, so a side that wrote no value inherits
    the other's, and two written values must be equal. Numbers compare exactly (0.05 and 0.050 are equal).
    """
    def same(first: Any, second: Any) -> bool:
        return to_fraction(first) == to_fraction(second)

    if symmetric:
        if field in base_declared and field in over_declared:
            value, ok = d_b[field], same(d_b[field], d_o[field]) if field in d_o else False
        elif field in over_declared and field in d_o:
            value, ok = d_o[field], True
        else:
            value, ok = d_b[field], True
    else:
        value = d_b[field]
        ok = field not in over_declared or (field in d_o and same(d_o[field], value))
    if not ok:
        raise RuntimeClosedError(
            _FLOOR_FIELD_CODES[field],
            path=[*path, "decision", field],
            message=(
                f"{field} of {floor_labels[1]} differs from {floor_labels[0]}: "
                f"a monitor matched by a floor must equal the floor's {field}, or omit it to inherit it"
            ),
        )
    return int(value) if field == "min_samples" else copy.deepcopy(value)


def _meet_monitor_pair(
    base_mon_raw: Mapping[str, Any],
    over_mon_raw: Mapping[str, Any],
    *,
    mode: str,  # "overlay" | "pack" | "meet"
    path: Sequence[Any] = ("monitors",),
    floor_labels: Optional[Tuple[str, str]] = None,
    over_declared: Collection[str] = _FLOOR_FIELDS,
    base_declared: Collection[str] = _FLOOR_FIELDS,
    symmetric: bool = False,
) -> Dict[str, Any]:
    """Meet two monitors field by field.

    ``floor_labels`` is set when a pack floor matches one of the two monitors (RFC 0015 §2.5), in an overlay and in a
    meet alike; a meet of two plain contracts has no floor and keeps taking the larger value. ``min_samples`` and
    ``max_unresolved_fraction`` are then not tightening fields. Each must equal the floor's value; omitting it (the field
    is not in ``over_declared``) inherits the floor's value. The labels name the floor side and the other side in the error.
    """
    base_mon = _with_monitor_defaults(base_mon_raw)
    over_mon = _with_monitor_defaults(over_mon_raw)
    if not _monitors_immutable_equal(base_mon, over_mon):
        raise RuntimeClosedError("runtime_incompatible_replacement", path=path)
    if not _schedules_equal(base_mon, over_mon):
        for group, field in (("window", "tumbling_hours"), ("window", "grace_minutes"), ("decision", "horizon_days"), ("decision", "false_alarm_budget")):
            if (base_mon.get(group) or {}).get(field) != (over_mon.get(group) or {}).get(field):
                raise RuntimeClosedError("evaluation_schedule_mismatch", path=[*path, group, field])
        raise RuntimeClosedError("evaluation_schedule_mismatch", path=path)
    weaken_code = "requirement_weaker_than_floor" if mode == "pack" else "runtime_overlay_weakens"
    merged = copy.deepcopy(dict(over_mon))
    d_b = base_mon.get("decision") or {}
    d_o = over_mon.get("decision") or {}
    d_m = dict(merged.get("decision") or {})

    if "confidence" in d_b and "confidence" in d_o:
        if mode != "meet" and to_fraction(d_o["confidence"]) < to_fraction(d_b["confidence"]):
            raise RuntimeClosedError(weaken_code, path=[*path, "decision", "confidence"])
        d_m["confidence"] = _tighter(d_b["confidence"], d_o["confidence"], smaller=False)
    for field in _FLOOR_FIELDS:
        if floor_labels is not None and field in d_b:
            d_m[field] = _floor_field_value(
                field, d_b, d_o, path=path, floor_labels=floor_labels,
                base_declared=base_declared, over_declared=over_declared, symmetric=symmetric)
        elif mode == "meet" and field in d_b and field not in d_o:
            d_m[field] = copy.deepcopy(d_b[field])  # one operand wrote it: the meet keeps it, whichever operand that is
        elif field == "min_samples" and field in d_b and field in d_o:
            ms_b, ms_o = int(d_b[field]), int(d_o[field])
            if mode != "meet" and ms_o < ms_b:
                raise RuntimeClosedError(weaken_code, path=[*path, "decision", field])
            d_m[field] = max(ms_b, ms_o)
        elif field == "max_unresolved_fraction" and field in d_b and field in d_o:
            if mode != "meet" and to_fraction(d_o[field]) > to_fraction(d_b[field]):
                raise RuntimeClosedError(weaken_code, path=[*path, "decision", field])
            d_m[field] = _tighter(d_b[field], d_o[field], smaller=True)
    merged["decision"] = d_m

    ep_b = base_mon.get("episode")
    ep_o = over_mon.get("episode")
    if isinstance(ep_b, Mapping) and isinstance(ep_o, Mapping):
        cw_b, cw_o = int(ep_b["closure_windows"]), int(ep_o["closure_windows"])
        ca_b, ca_o = int(ep_b["closure_max_age_hours"]), int(ep_o["closure_max_age_hours"])
        if mode != "meet" and (cw_o < cw_b or ca_o > ca_b):
            raise RuntimeClosedError(weaken_code, path=[*path, "episode", "closure_windows" if cw_o < cw_b else "closure_max_age_hours"])
        merged["episode"] = {
            "closure_windows": max(cw_b, cw_o),
            "closure_max_age_hours": min(ca_b, ca_o),
        }

    return merged


def _validate_floor_provenance(
    provenance: Sequence[Mapping[str, Any]],
    documents: Sequence[Mapping[str, Any]],
) -> None:
    """Require complete digest-bearing origin records for existing monitors.

    These local composition records are not proof of pack activation (§9.4).
    """
    # Several documents may declare a monitor of one name (the two operands of a meet): a record is valid when any of
    # them fits it, so the answer does not depend on operand order.
    monitors: Dict[str, List[Mapping[str, Any]]] = {}
    for doc in documents:
        for mon in doc.get("monitors") or []:
            monitors.setdefault(str(mon["name"]), []).append(mon)
    for idx, entry in enumerate(provenance):
        if not isinstance(entry, Mapping) or not all(
            isinstance(entry.get(key), str) and entry[key]
            for key in ("monitor", "pack_module", "pack_monitor", "pack_digest", "match")
        ):
            raise RuntimeClosedError("tenant_floor_outside_pack", path=["floor_provenance", idx])
        if (
            re.fullmatch(r"[0-9a-f]{64}", entry["pack_digest"]) is None
            or entry["match"] not in {"merged", "floor_only"}
            or not any(
                (entry["match"] == "floor_only") == (mon.get("applies_to") == "tenant_floor")
                for mon in monitors.get(entry["monitor"], [])
            )
        ):
            raise RuntimeClosedError("tenant_floor_outside_pack", path=["floor_provenance", idx])


def _check_authored_pack_rules(pack: Mapping[str, Any]) -> None:
    for resp_idx, resp in enumerate(pack.get("responses") or []):
        if not isinstance(resp, Mapping):
            continue
        for rule_idx, rl in enumerate(resp.get("rules") or []):
            if isinstance(rl, Mapping):
                trig = rl.get("trigger") or {}
                if "rule" in trig or any(
                    isinstance(g, Mapping) and "rule" in g
                    for field in ("only_while", "unless") for g in rl.get(field, [])
                ):
                    raise RuntimeClosedError("runtime_invalid_ladder", path=["responses", resp_idx, "rules", rule_idx])
            if isinstance(rl, Mapping) and rl.get("deploy", "never") != "never":
                raise RuntimeClosedError(
                    "response_deploy_without_promotion_monitor",
                    path=["responses", resp_idx, "rules", rule_idx, "deploy"],
                )

    # A composed module must not lend its monitors to an authored pack guard (§2.4/§7.3).
    if any(
        isinstance(rule, Mapping) and ("only_while" in rule or "unless" in rule)
        for response in pack.get("responses") or [] if isinstance(response, Mapping)
        for rule in response.get("rules") or []
    ):
        for issue in lint_pack(dict(pack)):
            if issue.get("severity") == "error" and any(
                field in issue.get("path", []) for field in ("only_while", "unless")
            ):
                raise RuntimeClosedError(issue["code"], path=issue["path"], message=issue["message"])


def require_known_version(*documents: Any) -> None:
    """The first check of every command and library function that reads a module or a pack (RFC 0015 section 2.9)."""
    from tvl.versions import declared_version_issues

    for document in documents:
        issues = declared_version_issues(document)
        if issues:
            raise RuntimeClosedError("unknown_tvl_version", path=["tvl_version"], message=issues[0]["message"])


def _require_monitored_requirements(pack: Mapping[str, Any]) -> None:
    """A pack requirement that no pack monitor observes could not be enforced: refuse it (never drop it silently)."""
    monitored = {
        mon.get("requirement") for mon in pack.get("monitors") or [] if isinstance(mon, Mapping)
    }
    for index, req in enumerate(pack.get("requirements") or []):
        if isinstance(req, Mapping) and req.get("name") not in monitored:
            raise RuntimeClosedError(
                "pack_requirement_unmonitored",
                path=["requirements", index, "name"],
                message="a pack requirement that no pack monitor observes could not be enforced; declare its monitor",
            )


_RUNTIME_SECTIONS = ("requirements", "monitors", "responses")


def _version_key(value: Any) -> Tuple[int, ...]:
    return tuple(int(part) for part in str(value).split("."))


def _newer_version(first: Mapping[str, Any], second: Mapping[str, Any]) -> Optional[Any]:
    """The declared version of a meet: the newest one either operand states, so a construct of either stays readable."""
    versions = [doc["tvl_version"] for doc in (first, second) if doc.get("tvl_version") is not None]
    return max(versions, key=_version_key) if versions else None


def _meet_sections(first: Mapping[str, Any], second: Mapping[str, Any]) -> None:
    """RFC 0015 section 2.5: a raw meet of two modules is defined for the runtime sections only.

    Every other section must be equal in both operands as canonical data; the module name comes from the first operand
    and the declared version is the newest one either operand states.
    """
    def section(doc: Mapping[str, Any], key: str) -> str:
        value = doc.get(key)
        if key == "tvl" and isinstance(value, Mapping):
            value = {k: v for k, v in value.items() if k != "module"}  # the name comes from the first operand
        return canonical_json_str(value) if key in doc else "<absent>"

    keys = sorted({*first, *second} - {*_RUNTIME_SECTIONS, "tvl_version"})
    differing = [key for key in keys if section(first, key) != section(second, key)]
    if differing:
        def name(doc: Mapping[str, Any]) -> str:
            module = (doc.get("tvl") or {}).get("module") if isinstance(doc.get("tvl"), Mapping) else None
            return str(module) if module is not None else "(unnamed)"

        raise RuntimeClosedError(
            "meet_incompatible_sections",
            path=[differing[0]],
            message=(
                f"a meet is defined only for requirements, monitors and responses; the first operand '{name(first)}' "
                f"and the second operand '{name(second)}' differ in {', '.join(differing)}: "
                "use an overlay to change those sections"
            ),
        )


def validate_packs(
    packs: Sequence[Mapping[str, Any]],
    *,
    checker_registry: Optional[Dict[str, Sequence[str]]] = None,
) -> None:
    """Syntax, schema and lint of every pack, before anything is composed with it. Raises ``RuntimeClosedError``."""
    from tvl.diagnostics import closed_lint_issue, closed_schema_issues, runtime_syntax_issues
    from tvl.schema import pack_validator

    require_known_version(*packs)
    for pack in packs:
        issues = runtime_syntax_issues(dict(pack)) or closed_schema_issues(pack_validator().iter_errors(dict(pack)))
        if not issues:
            issues = lint_pack(dict(pack), checker_registry=checker_registry)
        errors = [issue for issue in issues if issue.get("severity") == "error"]
        if errors:
            issue = closed_lint_issue(errors[0])
            raise RuntimeClosedError(str(issue["code"]), path=issue["path"], message=issue["message"])


def floor_records(
    documents: Sequence[Mapping[str, Any]], packs: Sequence[Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    """Floor records for the carried floor-only monitors of ``documents`` that the given packs declare (RFC 0015 §2.5).

    A module file carries no record of its floors: whoever can edit the module can edit a record in it. The authority
    is the packs handed to the command. A ``tenant_floor`` monitor of a previous output is recognised only when a given
    pack declares a monitor of the same name; composing that pack then pairs the two, so a tampered value is refused.
    """
    carried = {
        str(mon.get("name"))
        for document in documents
        if not ("pack" in document and "tvl" not in document)
        for mon in document.get("monitors") or []
        if isinstance(mon, Mapping) and mon.get("applies_to") == "tenant_floor"
    }
    records: List[Dict[str, Any]] = []
    for pack in packs:
        digest = canonical_json_digest(pack)
        for mon in pack.get("monitors") or []:
            name = str(mon.get("name"))
            if name in carried and not any(r["monitor"] == name for r in records):
                records.append({
                    "monitor": name, "pack_module": str((pack.get("pack") or {}).get("module", "")),
                    "pack_monitor": name, "pack_digest": digest, "match": "floor_only",
                })
    return records


def check_runtime_inputs(
    module: Mapping[str, Any],
    packs: Sequence[Mapping[str, Any]],
    *,
    checker_registry: Optional[Dict[str, Sequence[str]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The one order for every command that reads a module and packs (RFC 0015 §2.5): validate the packs, rebuild the
    floor records from them, then check the module with those records. Returns the records and the module's lint issues
    (warnings included). A carried floor-only monitor is never linted before the packs that vouch for it are known."""
    from tvl.diagnostics import closed_lint_issue, closed_schema_issues, runtime_syntax_issues
    from tvl.schema import pack_validator, validator

    require_known_version(module, *packs)
    validate_packs(packs, checker_registry=checker_registry)
    records = floor_records([module], packs)
    is_pack = "pack" in module and "tvl" not in module
    issues = runtime_syntax_issues(dict(module)) or closed_schema_issues(
        (pack_validator() if is_pack else validator()).iter_errors(dict(module)))
    if not issues:
        issues = (
            lint_pack(dict(module), checker_registry=checker_registry)
            if is_pack
            else lint_module(dict(module), checker_registry=checker_registry, floor_provenance=records)
        )
    errors = [issue for issue in issues if issue.get("severity") == "error"]
    if errors and packs and not is_pack and not runtime_syntax_issues(dict(module)) and not closed_schema_issues(
        validator().iter_errors(dict(module))
    ):
        # The module is well formed and the packs are known: a value it leaves out may be one a pack's floor supplies
        # (``min_samples``). The packs are composed into it first and the result is checked, as every compose does, so
        # the module that composes with a pack compiles with it to the same contract (RFC 0015 section 2.5).
        inherited = _composed_with_packs(module, packs, records)
        if inherited is not None:
            lint_issues = lint_module(inherited, checker_registry=checker_registry, floor_provenance=records)
            if not [issue for issue in lint_issues if issue.get("severity") == "error"]:
                return records, lint_issues
    if errors:
        issue = closed_lint_issue(errors[0])
        raise RuntimeClosedError(str(issue["code"]), path=issue["path"], message=issue["message"])
    return records, issues


def _composed_with_packs(
    module: Mapping[str, Any], packs: Sequence[Mapping[str, Any]], records: Sequence[Mapping[str, Any]]
) -> Optional[Dict[str, Any]]:
    """The module composed with every pack in order, or None when composing refuses it (the module's own findings stand)."""
    composed: Mapping[str, Any] = module
    provenance: List[Dict[str, Any]] = [dict(record) for record in records]
    try:
        for pack in packs:
            composed, provenance = compose_runtime_documents(pack, composed, operation="overlay", floor_provenance=provenance)
    except (RuntimeClosedError, KeyError, TypeError, AttributeError):
        return None
    return dict(composed)


def _json_key(value: Any) -> str:
    return canonical_json_str(value)


def _order_meet_sections(composed: Dict[str, Any]) -> None:
    """Put the requirements, monitors, responses and the rules of each response in one order (RFC 0015 section 2.5).

    The order is read from what each entry says (its identity and its content), never from its name, and the result
    of a meet is that order whichever operand came first. Entries of equal content are told apart by name last.
    """
    requirements = {str(r["name"]): r for r in composed.get("requirements") or [] if isinstance(r, Mapping) and "name" in r}
    monitors = {str(m["name"]): m for m in composed.get("monitors") or [] if isinstance(m, Mapping) and "name" in m}

    def monitor_key(mon: Mapping[str, Any], depth: int = 0) -> str:
        req = requirements.get(str(mon.get("requirement")))
        if req is not None and req.get("kind") in _OBLIGATION_KINDS:  # its key names the monitor it watches, not its name
            return repr(("obligation", requirement_key(req, depth)))
        return repr(_monitor_effective_key(dict(mon), dict(req) if req is not None else {}))

    def requirement_key(req: Mapping[str, Any], depth: int = 0) -> str:
        if req.get("kind") in _OBLIGATION_KINDS and str(req.get("of")) in monitors and depth < 4:
            return repr((req.get("kind"), req.get("unit"), monitor_key(monitors[str(req["of"])], depth + 1)))
        return repr(_requirement_identity(dict(req)))

    def monitor_name_key(name: Any) -> str:
        return monitor_key(monitors[str(name)]) if str(name) in monitors else str(name)

    def rule_content(rule: Mapping[str, Any]) -> Any:
        out = copy.deepcopy(dict(rule))
        trigger = out.get("trigger")
        if isinstance(trigger, dict) and "monitor" in trigger:
            trigger["monitor"] = monitor_name_key(trigger["monitor"])
        for field in ("only_while", "unless"):
            for guard in out.get(field) or []:
                if isinstance(guard, dict) and "monitor" in guard:
                    guard["monitor"] = monitor_name_key(guard["monitor"])
        return out

    if isinstance(composed.get("requirements"), list):
        composed["requirements"].sort(key=lambda r: (
            requirement_key(r), _json_key({k: v for k, v in r.items() if k not in {"name", "of"}}), str(r.get("name"))))
    if isinstance(composed.get("monitors"), list):
        composed["monitors"].sort(key=lambda m: (
            str(m.get("applies_to")), monitor_key(m),
            _json_key({k: v for k, v in m.items() if k not in {"name", "requirement"}}), str(m.get("name"))))
    if isinstance(composed.get("responses"), list):
        for resp in composed["responses"]:
            if isinstance(resp, dict) and isinstance(resp.get("rules"), list):
                resp["rules"].sort(key=lambda rule: str(rule.get("id")) if isinstance(rule, Mapping) else "")
        composed["responses"].sort(key=lambda resp: (
            _json_key([rule_content(r) for r in resp.get("rules") or [] if isinstance(r, Mapping)]), str(resp.get("name"))))


def _declared_floor_fields(doc: Mapping[str, Any]) -> Dict[str, Set[str]]:
    """For each monitor of ``doc``, the floor-fixed decision fields it wrote (defaults are filled elsewhere)."""
    return {
        str(m["name"]): {f for f in _FLOOR_FIELDS if f in (m.get("decision") or {})}
        for m in doc.get("monitors") or [] if isinstance(m, Mapping) and "name" in m
    }


def _omit_defaulted_floor_fields(
    composed: Dict[str, Any], operands: Sequence[Mapping[str, Any]], pinned: Set[str]
) -> None:
    """Leave out the ``min_samples`` and ``max_unresolved_fraction`` that only a default filled (RFC 0015 section 2.5).

    A monitor no operand gave one of them stays without it until a pack is applied to the monitor: writing the default
    would turn an omission, which inherits a floor's value, into a value that the floor must equal. A monitor a pack
    was matched to (``pinned``) holds the floor's values and keeps them.
    """
    for field in _FLOOR_FIELDS:
        declared = {
            str(mon.get("name"))
            for operand in operands
            for mon in operand.get("monitors") or []
            if isinstance(mon, Mapping) and field in (mon.get("decision") or {})
        }
        for mon in composed.get("monitors") or []:
            if isinstance(mon, dict) and str(mon.get("name")) not in declared | pinned and isinstance(mon.get("decision"), dict):
                mon["decision"].pop(field, None)


def compose_runtime_documents(
    base: Mapping[str, Any],
    overlay: Mapping[str, Any],
    *,
    operation: str = "overlay",  # "overlay" | "meet"
    post_validate_without_provenance: bool = False,
    floor_provenance: Optional[Sequence[Mapping[str, Any]]] = None,
    lint_result: bool = True,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Compose base and overlay (module/module or pack/module) under overlay or meet semantics (§9)."""
    if operation not in {"overlay", "meet"}:
        raise RuntimeClosedError("runtime_invalid_profile")
    require_known_version(base, overlay)
    base_is_pack = "pack" in base and "tvl" not in base
    overlay_is_pack = "pack" in overlay and "tvl" not in overlay
    if operation == "meet" and not base_is_pack and not overlay_is_pack:
        _meet_sections(base, overlay)
    for doc, is_pack in ((base, base_is_pack), (overlay, overlay_is_pack)):
        if is_pack:
            _require_monitored_requirements(doc)
    if overlay_is_pack and not base_is_pack:
        if operation != "meet":
            raise RuntimeClosedError("runtime_invalid_profile")
        base, overlay = overlay, base
        base_is_pack, overlay_is_pack = True, False
    if base_is_pack and overlay_is_pack and operation != "meet":
        raise RuntimeClosedError("runtime_invalid_profile")
    if operation == "meet" and base_is_pack == overlay_is_pack:
        # The result is built from the second operand's names, so the operands swap: the pack name and the monitor and
        # requirement names of a meet come from the first operand, and nothing else depends on the order (RFC 0015 §2.5).
        base, overlay = overlay, base
    # RFC 0003 §7.6 item 9: a pack has no promotion monitors, so a floor can never declare a deploy.
    # Check the authored pack before reference rewriting lets its rule borrow a module's promotion monitor.
    for doc in (base, overlay):
        if "pack" in doc and "tvl" not in doc:
            _check_authored_pack_rules(doc)
    composed = copy.deepcopy(dict(overlay))
    if operation == "meet" and base_is_pack == overlay_is_pack and _newer_version(base, overlay) is not None:
        composed["tvl_version"] = copy.deepcopy(_newer_version(base, overlay))
    previous_provenance = floor_provenance if floor_provenance is not None else []
    _validate_floor_provenance(previous_provenance, [overlay] if base_is_pack else [base, overlay])
    provenance = [copy.deepcopy(dict(entry)) for entry in previous_provenance]
    proven_floors = {entry["monitor"] for entry in provenance if entry["match"] == "floor_only"}
    for doc in (base, overlay):
        if "pack" in doc and "tvl" not in doc:
            continue
        for idx, mon in enumerate(doc.get("monitors") or []):
            if mon.get("applies_to") == "tenant_floor" and mon.get("name") not in proven_floors:
                raise RuntimeClosedError("tenant_floor_outside_pack", path=["monitors", idx, "applies_to"])

    if base_is_pack:
        # Pack floor composition (§9.4)
        mode = "meet" if operation == "meet" else "pack"
        is_meet = operation == "meet"
        pack_mod_name = str((base.get("pack") or {}).get("module", ""))
        pack_digest = canonical_json_digest(base)

        pack_reqs = {str(r["name"]): copy.deepcopy(dict(r)) for r in (base.get("requirements") or [])}
        pack_mons = [_with_monitor_defaults(m) for m in (base.get("monitors") or [])]

        mod_reqs_list = [copy.deepcopy(dict(r)) for r in (overlay.get("requirements") or [])]
        mod_reqs_by_name = {str(r["name"]): r for r in mod_reqs_list}
        mod_mons_list = [_with_monitor_defaults(m) for m in (overlay.get("monitors") or [])]
        mod_mons_by_name = {str(m["name"]): m for m in mod_mons_list}
        # Defaults are filled above; whether a monitor wrote min_samples decides between "must equal" and "inherit".
        declared_fields = _declared_floor_fields(overlay)
        pack_declared_fields = _declared_floor_fields(base)

        alias_map: Dict[str, str] = {}
        matched_pack_mons: Dict[str, List[Tuple[str, str]]] = {}  # pack monitor name -> [(match_kind, composed monitor name)]
        if overlay_is_pack:
            for mon in mod_mons_list:
                provenance.append({
                    "monitor": mon["name"], "pack_module": overlay["pack"]["module"],
                    "pack_monitor": mon["name"], "pack_digest": canonical_json_digest(overlay),
                    "match": "floor_only",
                })

        # Pass 1 pairs primary and burn monitors; pass 2 rewrites the pack's `of` references and pairs the obligation
        # monitors, whose identity reads the rewritten reference (RFC 0003 section 9.4). A pack monitor pairs with every
        # module monitor of its effective key (a carried floor and an agent monitor of the same key are both held to
        # it), and a name decides nothing but the error for a same-named monitor of another identity.
        carried_reqs: Set[str] = set()  # requirements this pack added to the result, shared by its monitors
        req_alias: Dict[str, List[str]] = {}  # pack requirement name -> its names in the result, for `protects`
        for obligation in (False, True):
            for pm in pack_mons:
                pm_name = str(pm["name"])
                pr = copy.deepcopy(pack_reqs[str(pm["requirement"])])
                if (pr.get("kind") in _OBLIGATION_KINDS) != obligation:
                    continue
                if obligation and "of" in pr and str(pr["of"]) in alias_map:
                    pr["of"] = alias_map[str(pr["of"])]
                pm_key = _monitor_effective_key(pm, pr)
                paired: List[Dict[str, Any]] = []
                for mm in mod_mons_list:
                    mr = mod_reqs_by_name[str(mm["requirement"])]
                    if (mr.get("kind") in _OBLIGATION_KINDS) != obligation:
                        continue
                    same_key = _monitor_effective_key(mm, mr) == pm_key
                    same_name = (
                        not obligation
                        and _requirement_identity(mr)[0] == _requirement_identity(pr)[0]
                        and mm.get("name") == pm_name
                    )
                    if same_key or same_name:
                        paired.append(mm)

                if not paired:
                    # A second monitor of a requirement the result already holds a monitor for (a burn monitor beside the
                    # primary one: the module's own, or one an earlier pack brought) watches that requirement, whatever
                    # it is called there (RFC 0015 section 2.5).
                    own = next(
                        (req for req in mod_reqs_list
                         if not obligation and str(req["name"]) not in carried_reqs
                         and _requirement_identity(req) == _requirement_identity(pr)
                         and any(str(m["requirement"]) == str(req["name"]) for m in mod_mons_list)),
                        None,
                    )
                    if own is not None:
                        if pm_name in mod_mons_by_name:
                            raise RuntimeClosedError("runtime_name_collision", path=["monitors"])
                        merged_req = _meet_requirement_pair(pr, own, mode=mode, path=["requirements", mod_reqs_list.index(own)])
                        merged_req["name"] = str(own["name"])
                        # Replace, not update: the meet may drop a key (blocks_promotion), and update() would keep it.
                        own.clear()
                        own.update(merged_req)
                        pr = own
                    elif pm_name in mod_mons_by_name or (str(pr["name"]) in mod_reqs_by_name and str(pr["name"]) not in carried_reqs):
                        raise RuntimeClosedError("runtime_name_collision", path=["monitors"])
                    elif str(pr["name"]) not in carried_reqs:
                        mod_reqs_list.append(pr)
                        mod_reqs_by_name[str(pr["name"])] = pr
                        carried_reqs.add(str(pr["name"]))
                    pm_copy = copy.deepcopy(pm)
                    pm_copy["requirement"] = str(pr["name"])
                    pm_copy["applies_to"] = "tenant_floor"
                    mod_mons_list.append(pm_copy)
                    mod_mons_by_name[pm_name] = pm_copy
                    matched_pack_mons[pm_name] = [("floor_only", pm_name)]
                    req_alias.setdefault(str(pm["requirement"]), []).append(str(pr["name"]))
                    continue

                matches: List[Tuple[str, str]] = []
                for paired_mm in paired:
                    mm_name = str(paired_mm["name"])
                    mr_name = str(paired_mm["requirement"])
                    req_alias.setdefault(str(pm["requirement"]), []).append(mr_name)
                    mr = mod_reqs_by_name[mr_name]
                    merged_req = _meet_requirement_pair(pr, mr, mode=mode, path=["requirements", mod_reqs_list.index(mr)])
                    merged_req["name"] = mr_name
                    # Replace, not update: the meet may drop a key (blocks_promotion), and update() would keep it.
                    mr.clear()
                    mr.update(merged_req)
                    # Pack names are aliases only after requirement identity has matched.
                    aliased_pm = dict(pm, requirement=mr_name)
                    merged_mon = _meet_monitor_pair(
                        aliased_pm, paired_mm, mode=mode, path=["monitors", mod_mons_list.index(paired_mm)],
                        floor_labels=(
                            f"monitor '{pm_name}' of pack '{pack_mod_name}'",
                            _floor_label("module", mm_name, provenance, paired_mm),
                        ),
                        over_declared=declared_fields.get(mm_name, _FLOOR_FIELDS),
                        base_declared=pack_declared_fields.get(pm_name, _FLOOR_FIELDS),
                        symmetric=is_meet and overlay_is_pack,
                    )
                    merged_mon["name"] = mm_name
                    merged_mon["requirement"] = mr_name
                    merged_mon["applies_to"] = paired_mm.get("applies_to", "agent")
                    paired_mm.update(merged_mon)
                    matches.append(("floor_only" if merged_mon["applies_to"] == "tenant_floor" else "merged", mm_name))
                # The pack monitor's name is an alias of the carried floor of its own name when there is one, else of
                # the first monitor it paired with.
                alias_map[pm_name] = next((n for _, n in matches if n == pm_name), matches[0][1])
                matched_pack_mons[pm_name] = matches

        # Build provenance in pack-monitor order
        for pm in pack_mons:
            pm_name = str(pm["name"])
            for match_kind, comp_mon_name in matched_pack_mons[pm_name]:
                record = {
                    "monitor": comp_mon_name,
                    "pack_module": pack_mod_name,
                    "pack_monitor": pm_name,
                    "pack_digest": pack_digest,
                    "match": match_kind,
                }
                if record not in provenance:  # composing a pack again records nothing new
                    provenance.append(record)

        # Pass 3: Responses (rewrite pack trigger.monitor aliases and merge)
        mod_resps_list = [copy.deepcopy(dict(r)) for r in (overlay.get("responses") or [])]
        mod_resps_by_name = {str(r["name"]): r for r in mod_resps_list}
        for resp_idx, pr_resp in enumerate(base.get("responses") or []):
            pr_copy = copy.deepcopy(dict(pr_resp))
            for rule_idx, rl in enumerate(pr_copy.get("rules") or []):
                names = rl.get("protects", [])
                if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                    raise RuntimeClosedError(
                        "runtime_invalid_profile", path=["responses", resp_idx, "rules", rule_idx, "protects"])
                trig = rl.get("trigger")
                if isinstance(trig, dict) and str(trig.get("monitor")) in alias_map:
                    trig["monitor"] = alias_map[str(trig["monitor"])]
                for field in ("only_while", "unless"):
                    for guard in rl.get(field, []):
                        if "monitor" in guard and guard["monitor"] in alias_map:
                            guard["monitor"] = alias_map[guard["monitor"]]
                if rl.get("do") == "notify":
                    rl["severity"] = rl.get("severity", "critical")
                if "protects" in rl:
                    rl["protects"] = list(dict.fromkeys(
                        name for own in rl["protects"] for name in req_alias.get(str(own), [own])))
            r_name = str(pr_copy["name"])
            if r_name in mod_resps_by_name:
                target_resp = mod_resps_by_name[r_name]
                target_resp["rules"] = _merge_rules(
                    pr_copy.get("rules") or [],
                    target_resp.get("rules") or [],
                    is_meet=is_meet,
                    base_is_pack=True,
                    path=["responses", mod_resps_list.index(target_resp)],
                )
            else:
                mod_resps_list.append(pr_copy)
                mod_resps_by_name[r_name] = pr_copy

        composed["requirements"] = mod_reqs_list
        composed["monitors"] = mod_mons_list
        if mod_resps_list or "responses" in overlay or "responses" in base:
            composed["responses"] = mod_resps_list

    else:
        # Module overlay or meet (§9.1–§9.3, §9.4 "Meet without a candidate")
        mode = "meet" if operation == "meet" else "overlay"
        is_meet = mode == "meet"

        # Requirements
        if "requirements" in base or "requirements" in overlay:
            if "requirements" not in overlay:
                composed["requirements"] = copy.deepcopy(list(base.get("requirements") or []))
            else:
                base_reqs = [copy.deepcopy(dict(r)) for r in (base.get("requirements") or [])]
                over_reqs = [copy.deepcopy(dict(r)) for r in (overlay.get("requirements") or [])]
                over_by_name = {str(r["name"]): r for r in over_reqs}
                res_reqs: List[Dict[str, Any]] = []
                seen_r: Set[str] = set()
                for br in base_reqs:
                    rname = str(br["name"])
                    seen_r.add(rname)
                    if rname not in over_by_name:
                        if not is_meet:
                            raise RuntimeClosedError("runtime_overlay_weakens", path=["requirements"])
                        res_reqs.append(br)
                    else:
                        res_reqs.append(_meet_requirement_pair(br, over_by_name[rname], mode=mode, path=["requirements", over_reqs.index(over_by_name[rname])]))
                for orq in over_reqs:
                    rname = str(orq["name"])
                    if rname not in seen_r:
                        res_reqs.append(orq)
                composed["requirements"] = res_reqs

        # Monitors
        if "monitors" in base or "monitors" in overlay:
            if "monitors" not in overlay:
                composed["monitors"] = [_with_monitor_defaults(m) for m in (base.get("monitors") or [])]
            else:
                base_mons = [_with_monitor_defaults(m) for m in (base.get("monitors") or [])]
                over_mons = [_with_monitor_defaults(m) for m in (overlay.get("monitors") or [])]
                declared_fields = _declared_floor_fields(overlay)
                base_declared_fields = _declared_floor_fields(base)
                floor_monitor_names = {str(entry["monitor"]) for entry in provenance}
                over_m_by_name = {str(m["name"]): m for m in over_mons}
                res_mons: List[Dict[str, Any]] = []
                seen_m: Set[str] = set()
                for bm in base_mons:
                    mname = str(bm["name"])
                    seen_m.add(mname)
                    if mname not in over_m_by_name:
                        if not is_meet:
                            raise RuntimeClosedError("runtime_overlay_weakens", path=["monitors"])
                        res_mons.append(bm)
                    else:
                        floor_matched = mname in floor_monitor_names
                        meet_pair_applies_to = (
                            "tenant_floor"
                            if bm.get("applies_to") == "tenant_floor" and over_m_by_name[mname].get("applies_to") == "tenant_floor"
                            else "agent"
                        )
                        res_mons.append(_meet_monitor_pair(
                            bm, over_m_by_name[mname], mode=mode, path=["monitors", over_mons.index(over_m_by_name[mname])],
                            floor_labels=(
                                _floor_label("base", mname, provenance),
                                f"overlay monitor '{mname}'",
                            ) if floor_matched else None,
                            over_declared=declared_fields.get(mname, _FLOOR_FIELDS),
                            base_declared=base_declared_fields.get(mname, _FLOOR_FIELDS),
                            symmetric=is_meet,
                        ))
                        if is_meet and floor_matched:
                            # Which operand carries the floor must not decide the result: a floor-only monitor met with
                            # an agent monitor is an agent monitor that the floor binds, as in a pack composition.
                            res_mons[-1]["applies_to"] = meet_pair_applies_to
                            for entry in provenance:
                                if entry["monitor"] == mname:
                                    entry["match"] = "floor_only" if meet_pair_applies_to == "tenant_floor" else "merged"
                for om in over_mons:
                    mname = str(om["name"])
                    if mname not in seen_m:
                        res_mons.append(om)
                composed["monitors"] = res_mons

        # Responses
        if "responses" in base or "responses" in overlay:
            if "responses" not in overlay:
                composed["responses"] = copy.deepcopy(list(base.get("responses") or []))
            else:
                base_resps = [copy.deepcopy(dict(r)) for r in (base.get("responses") or [])]
                over_resps = [copy.deepcopy(dict(r)) for r in (overlay.get("responses") or [])]
                over_resp_by_name = {str(r["name"]): r for r in over_resps}
                res_resps: List[Dict[str, Any]] = []
                seen_resp: Set[str] = set()
                for bresp in base_resps:
                    rname = str(bresp["name"])
                    seen_resp.add(rname)
                    if rname not in over_resp_by_name:
                        if not is_meet:
                            raise RuntimeClosedError("runtime_overlay_weakens", path=["responses"])
                        res_resps.append(bresp)
                    else:
                        merged_r = copy.deepcopy(over_resp_by_name[rname])
                        merged_r["rules"] = _merge_rules(
                            bresp.get("rules") or [],
                            merged_r.get("rules") or [],
                            is_meet=is_meet,
                            path=["responses", over_resps.index(over_resp_by_name[rname])],
                        )
                        res_resps.append(merged_r)
                for oresp in over_resps:
                    rname = str(oresp["name"])
                    if rname not in seen_resp:
                        for rl in oresp.get("rules") or []:
                            if rl.get("do") == "notify":
                                rl["severity"] = rl.get("severity", "critical")
                        res_resps.append(oresp)
                composed["responses"] = res_resps

    if not overlay_is_pack:
        module_operands = [doc for doc in (base, overlay) if not ("pack" in doc and "tvl" not in doc)]
        pinned_names = {name for matches in (matched_pack_mons if base_is_pack else {}).values() for _kind, name in matches}
        pinned_names |= {str(entry["monitor"]) for entry in provenance if not base_is_pack}
        _omit_defaulted_floor_fields(composed, module_operands, pinned_names)
    if operation == "meet":
        _order_meet_sections(composed)

    # Post-composition validation (§9.5) directly on the composed document (no float-conversion copy)
    _validate_floor_provenance(provenance, [composed])
    prov_to_pass = None if post_validate_without_provenance else provenance
    if not lint_result:
        # A step that packs are composed into next (``tvl-compose --pack ... --meet``): a value an operand leaves out
        # may be one a pack supplies, and the result of the last step is linted (RFC 0015 section 2.5).
        return composed, provenance
    issues = lint_pack(composed) if overlay_is_pack else lint_module(composed, floor_provenance=prov_to_pass)
    errors = [iss for iss in issues if iss.get("severity") == "error"]
    if errors:
        raise RuntimeClosedError(str(errors[0]["code"]), path=errors[0]["path"], message=errors[0]["message"])

    return composed, provenance
