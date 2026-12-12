"""Validate declarations and compile local and hosted TVL runtime contracts."""

from __future__ import annotations

import copy
from tvl.canonical import RuntimeClosedError, canonical_json_digest
from tvl.lints import _CUSTOMER_CHECKER_RE, _RUNTIME_IDENT_RE, _rule_source_monitor, _uses_17_constructs
from tvl.runtime_compose import check_runtime_inputs, compose_runtime_documents, require_known_version
from tvl.runtime_projection import has_projected_15_construct, has_projected_reactive_construct, project_runtime_declarations, validate_projected_contract
from tvl.schema import runtime_local_validator
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


def _check_deploy_gates(doc: Mapping[str, Any]) -> None:
    """Fail closed unless every ``deploy: if_promoted`` rule keeps a promotion monitor on its requirement."""
    mons = {
        str(m.get("name")): m for m in doc.get("monitors") or [] if isinstance(m, Mapping)
    }
    gated = {
        m.get("requirement") for m in mons.values() if m.get("phase") == "promotion"
    }
    for resp_idx, resp in enumerate(doc.get("responses") or []):
        if not isinstance(resp, Mapping):
            continue
        for rule_idx, rl in enumerate(resp.get("rules") or []):
            if not isinstance(rl, Mapping) or rl.get("deploy", "never") == "never":
                continue
            path = ["responses", resp_idx, "rules", rule_idx, "deploy"]
            if rl.get("do") != "optimize" or rl.get("deploy") != "if_promoted":
                raise RuntimeClosedError("runtime_invalid_ladder", path=path)
            trig = rl.get("trigger") if isinstance(rl.get("trigger"), Mapping) else {}
            mon = mons.get(str(trig.get("monitor")))
            if mon is None or mon.get("requirement") not in gated:
                raise RuntimeClosedError("response_deploy_without_promotion_monitor", path=path)


def _require_json_value(value: Any, depth: int = 0) -> None:
    """Refuse a token map that holds a value JSON cannot carry.

    A YAML token map may hold a date, a set, binary data or a mapping key that is not a
    string. The compiler digests the map as canonical JSON, which cannot encode these, so
    the map is refused here as a coded document error rather than failing later."""
    if depth > 200:
        raise RuntimeClosedError("runtime_unresolved_alias", path=["tokens"], message="Token map is nested too deeply")
    if value is None or isinstance(value, (bool, int, float, str)):
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _require_json_value(item, depth + 1)
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise RuntimeClosedError("runtime_unresolved_alias", path=["tokens"], message="Token map keys must be strings")
            _require_json_value(item, depth + 1)
        return
    raise RuntimeClosedError("runtime_unresolved_alias", path=["tokens"], message="Token map holds a value JSON cannot carry")


def compile_runtime_document(
    doc: Mapping[str, Any],
    *,
    token_map_doc: Optional[Mapping[str, Any]],
    packs: Optional[Sequence[Mapping[str, Any]]] = None,
    checker_registry_doc: Optional[Mapping[str, Any]] = None,
    toolchain_version: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Compile declarations to closed exchange artifacts; evaluation requires an external engine."""
    # The first check of the compiler (RFC 0015 section 2.9): nothing reads a construct of a document whose declared
    # language version is not a known one.
    require_known_version(doc, *(packs or []))
    if toolchain_version is None:
        # The stamp is the installed package version, so a release cannot forget to bump it.
        from tvl import __version__ as toolchain_version
    if _uses_17_constructs(doc):
        # DRAFT RFC 0011/0012: projection format /4 is not implemented; refuse rather than drop a construct.
        raise RuntimeClosedError("unsupported_construct", construct="tvl_1_7_draft")
    is_pack = "pack" in doc and "tvl" not in doc
    if is_pack and packs:
        raise RuntimeClosedError("runtime_invalid_profile")

    # Parse optional checker registry
    checker_reg_map: Optional[Dict[str, Sequence[str]]] = None
    checker_labels_list: Optional[List[Mapping[str, Any]]] = None
    checker_reg_digest: Optional[str] = None
    has_customer_checker = False
    for r in doc.get("requirements") or []:
        if isinstance(r, Mapping):
            for k in ("violation", "among"):
                p = r.get(k)
                if isinstance(p, Mapping) and str(p.get("checker", "")).startswith("customer:"):
                    has_customer_checker = True

    if checker_registry_doc is not None:
        if (
            not isinstance(checker_registry_doc, Mapping)
            or checker_registry_doc.get("format") != "tvl-checker-registry/1"
            or not isinstance(checker_registry_doc.get("checkers"), list)
        ):
            raise RuntimeClosedError("runtime_unknown_kind")
        checker_reg_map = {}
        checker_labels_list = []
        for entry in checker_registry_doc["checkers"]:
            if not isinstance(entry, Mapping):
                raise RuntimeClosedError("runtime_unknown_kind")
            cid = entry.get("checker")
            lbls = entry.get("labels")
            if (
                not isinstance(cid, str)
                or not _CUSTOMER_CHECKER_RE.match(cid)
                or cid in checker_reg_map
                or not isinstance(lbls, list)
                or not lbls
                or not all(isinstance(x, str) and _RUNTIME_IDENT_RE.match(x) for x in lbls)
                or len(set(lbls)) != len(lbls)
            ):
                raise RuntimeClosedError("runtime_unknown_kind")
            checker_reg_map[cid] = list(lbls)
            checker_labels_list.append(entry)
        if has_customer_checker:
            checker_reg_digest = canonical_json_digest(checker_registry_doc)
    elif has_customer_checker:
        checker_reg_map = {}

    # Step 1: the packs first, then the floor records rebuilt from them, then the module (RFC 0015 section 2.5)
    records, issues = check_runtime_inputs(doc, list(packs or []), checker_registry=checker_reg_map)

    # Step 2: Compose with each --pack (recording packs_checked; contract keeps module's own monitors per §16.3 item 10)
    working_doc = copy.deepcopy(dict(doc))
    # The module's own requirements stay in its contract even when no monitor names them
    # (RFC 0003 §11.5: compiled arrays are normalized source declarations).
    # A floor-only monitor carried in the input vouched for by a pack is the pack's contract, not the module's; so is a
    # requirement that only such monitors name.
    carried_floors = {r["monitor"] for r in records if r["match"] == "floor_only"}
    carried_floor_reqs = {
        m.get("requirement") for m in doc.get("monitors") or [] if isinstance(m, Mapping) and m.get("name") in carried_floors
    } - {
        m.get("requirement") for m in doc.get("monitors") or [] if isinstance(m, Mapping) and m.get("name") not in carried_floors
    }
    module_req_names = {
        r.get("name") for r in doc.get("requirements") or [] if isinstance(r, Mapping)
    } - carried_floor_reqs
    packs_checked: List[Dict[str, str]] = []
    if packs:
        if not isinstance(token_map_doc, Mapping) or token_map_doc.get("format") != "tvl-token-map/1":
            raise RuntimeClosedError("runtime_unresolved_alias", path=["tokens"], message="Expected tvl-token-map/1 with tokens entries")
        _require_json_value(token_map_doc)
        # Each pack composes against the result so far, floor-only monitors included, exactly as tvl-compose does
        # (RFC 0015 §2.8). Only the final result is filtered down to the module's own contract.
        accumulated: Mapping[str, Any] = working_doc
        provenance: List[Dict[str, Any]] = records
        for p_doc in packs:
            accumulated, provenance = compose_runtime_documents(
                p_doc, accumulated, operation="overlay", floor_provenance=provenance
            )
            p_contract, _, _ = compile_runtime_document(
                p_doc,
                token_map_doc=token_map_doc,
                checker_registry_doc=checker_registry_doc,
                toolchain_version=toolchain_version,
            )
            packs_checked.append(
                {
                    "pack_module_ref": p_contract["declarations"]["pack"]["module"],
                    "pack_contract_digest": canonical_json_digest(p_contract),
                }
            )
        # Keep only agent-scope monitors on the module's own contract while retaining tightened fields and composed responses
        agent_mons = [m for m in accumulated.get("monitors") or [] if m.get("applies_to") != "tenant_floor"]
        agent_mon_names = {str(m.get("name")) for m in agent_mons}
        agent_req_names = {m.get("requirement") for m in agent_mons}
        agent_reqs = [
            r
            for r in accumulated.get("requirements") or []
            if r.get("name") in agent_req_names or r.get("name") in module_req_names
        ]
        # A rule the module wrote is the module's, whichever monitor it watches; only the rules a pack brought, which
        # watch a monitor of a floor, are left to the pack's own contract. A rule is the pack's when a pack declares a
        # rule of that id in a response of that name.
        pack_rule_ids = {
            (str(resp.get("name")), str(rl.get("id")))
            for p_doc in packs
            for resp in p_doc.get("responses") or [] if isinstance(resp, Mapping)
            for rl in resp.get("rules") or [] if isinstance(rl, Mapping)
        }
        agent_resps: List[Dict[str, Any]] = []
        for resp in accumulated.get("responses") or []:
            if not isinstance(resp, Mapping):
                continue
            response_rules = {rl["id"]: rl for rl in resp.get("rules") or []}
            kept_rules = [
                copy.deepcopy(dict(rl))
                for rl in (resp.get("rules") or [])
                if isinstance(rl, Mapping)
                and (
                    (str(resp.get("name")), str(rl.get("id"))) not in pack_rule_ids
                    or (isinstance(rl.get("trigger"), Mapping) and _rule_source_monitor(dict(rl), response_rules) in agent_mon_names)
                )
            ]
            if kept_rules:
                resp_copy = copy.deepcopy(dict(resp))
                resp_copy["rules"] = kept_rules
                agent_resps.append(resp_copy)
        working_doc["requirements"] = agent_reqs
        working_doc["monitors"] = agent_mons
        if agent_resps or "responses" in working_doc:
            working_doc["responses"] = agent_resps

    # Composition may rewrite rules and drop floor monitors: re-check every deploy gate (RFC 0003 §7.6)
    _check_deploy_gates(working_doc)
    # Composition already validates guards against the full composed document. A retained
    # agent notification can reference a floor monitor supplied by a checked pack contract;
    # do not require that monitor's evaluator to appear again in this agent contract.

    # Step 3: Projection with token map (§8.2)
    if (
        not isinstance(token_map_doc, Mapping)
        or token_map_doc.get("format") != "tvl-token-map/1"
        or not isinstance(token_map_doc.get("tokens"), list)
    ):
        raise RuntimeClosedError("runtime_unresolved_alias", path=["tokens"], message="Expected tvl-token-map/1 with tokens entries")
    _require_json_value(token_map_doc)

    local_decls, hosted_decls, backend_profiles, used_tokens = project_runtime_declarations(
        working_doc,
        token_map=token_map_doc["tokens"],
        checker_labels=checker_labels_list,
    )

    # Select the wire format from projected constructs, not the authored version.
    # Empty guards are omitted by projection and preserve the frozen /1 artifacts.
    has_15_construct = has_projected_15_construct(hosted_decls)
    has_reactive_construct = has_projected_reactive_construct(hosted_decls)
    compiled_version = "1.5" if has_15_construct else ("1.4" if has_reactive_construct else "1.3")
    format_version = "3" if has_15_construct else ("2" if has_reactive_construct else "1")
    contract: Dict[str, Any] = {
        "format": f"tvl-runtime-contract/{format_version}",
        "tvl_version": compiled_version,
        "document": "pack" if is_pack else "module",
        "declarations": hosted_decls,
        "backend_profiles": backend_profiles,
        "packs_checked": packs_checked,
        "toolchain": {"name": "tvl", "version": toolchain_version},
    }
    contract_digest = canonical_json_digest(contract)

    customer_monitors = [
        str(m["name"])
        for m in local_decls["monitors"]
        if m.get("phase") == "runtime" and (m.get("evidence") or {}).get("source") == "customer_side"
    ]
    harness_monitors = [
        str(m["name"])
        for m in local_decls["monitors"]
        if m.get("phase") == "promotion"
    ]
    guards: List[Dict[str, str]] = []
    for resp in local_decls["responses"]:
        for rl in resp.get("rules") or []:
            if rl.get("do") in {"block_action", "halt_unit"}:
                guards.append(
                    {
                        "response": str(resp["name"]),
                        "rule_id": str(rl["id"]),
                        "monitor": str(rl["trigger"]["monitor"]),
                        "action": str(rl["do"]),
                        "on_check_error": str(rl["on_check_error"]),
                    }
                )

    local_prog: Dict[str, Any] = {
        "format": f"tvl-runtime-local/{format_version}",
        "tvl_version": compiled_version,
        "document": "pack" if is_pack else "module",
        "contract_digest": contract_digest,
        "source_digest": canonical_json_digest(local_decls),
        "token_map_digest": canonical_json_digest(token_map_doc),
        "checker_registry_digest": checker_reg_digest,
        "declarations": local_decls,
        "tokens": used_tokens,
        "customer_monitors": customer_monitors,
        "harness_monitors": harness_monitors,
        "guards": guards,
    }

    # Validate generated contract and local program against their schemas and projection invariants
    validate_projected_contract(
        contract,
        doc=working_doc,
        used_tokens=used_tokens,
        checker_labels=checker_labels_list,
    )
    if list(runtime_local_validator(local_prog["format"]).iter_errors(local_prog)):
        raise RuntimeClosedError("runtime_invalid_profile")

    return contract, local_prog, issues
