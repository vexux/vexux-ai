"""Application-specific correlation of registered investigation graph results."""

from __future__ import annotations

from typing import Any, Iterable


def _flatten_graph_items(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if isinstance(result, dict):
        return [result]
    return []


def _extract_identifier(node: Any, identifier_key: str) -> str | None:
    if not isinstance(node, dict):
        return None
    properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
    value = properties.get(identifier_key)
    if value is None:
        value = node.get(identifier_key)
    return str(value) if value is not None else None


def correlate_investigation_graph_results(
    results: Iterable[dict[str, Any]],
    customer_id: str | None = None,
) -> dict[str, Any]:
    account_ids: set[str] = set()
    case_ids: set[str] = set()
    device_ids: set[str] = set()
    related_customers: set[str] = set()
    source_graphs: set[str] = set()
    graph_results = [
        result for result in results if isinstance(result, dict)
    ]

    if customer_id is None:
        for result in graph_results:
            parameters = result.get("parameters")
            if isinstance(parameters, dict):
                candidate = parameters.get("node_id")
                if isinstance(candidate, str) and candidate.startswith("C"):
                    customer_id = candidate
                    break

    if customer_id:
        for result in graph_results:
            graph_name = result.get("graph_name") or result.get("source")
            if not isinstance(graph_name, str) or not graph_name.strip():
                continue
            parameters = result.get("parameters")
            request_node = (
                parameters.get("node_id")
                if isinstance(parameters, dict)
                else None
            )
            for item in _flatten_graph_items(result.get("result")):
                relationship = item.get("relationship")
                node = item.get("node")
                if not isinstance(relationship, dict) or not isinstance(node, dict):
                    continue
                source_id = relationship.get("source")
                target_id = relationship.get("target")
                node_id = node.get("id")
                if not all(
                    isinstance(value, str) and value
                    for value in (source_id, target_id, node_id)
                ):
                    continue
                endpoints = {source_id, target_id}
                if node_id not in endpoints:
                    continue
                source_graphs.add(graph_name)

                if customer_id in endpoints:
                    neighbor_id = (
                        target_id if source_id == customer_id else source_id
                    )
                    account_id = _extract_identifier(node, "account_id")
                    case_id = _extract_identifier(node, "case_id")
                    device_id = _extract_identifier(node, "device_id")
                    label = str(node.get("label") or "").lower()
                    if account_id and label == "account":
                        account_ids.add(account_id)
                    if case_id and label in {"fraudcase", "fraud_case", "case"}:
                        case_ids.add(case_id)
                    if device_id and label == "device":
                        device_ids.add(device_id)
                    if (
                        neighbor_id != customer_id
                        and label == "customer"
                        and node_id == neighbor_id
                    ):
                        related_customers.add(neighbor_id)

    for result in graph_results:
        graph_name = result.get("graph_name") or result.get("source")
        parameters = result.get("parameters")
        request_node = (
            parameters.get("node_id")
            if isinstance(parameters, dict)
            else None
        )
        if (
            not isinstance(graph_name, str)
            or not isinstance(request_node, str)
            or request_node not in device_ids
        ):
            continue
        for item in _flatten_graph_items(result.get("result")):
            relationship = item.get("relationship")
            node = item.get("node")
            if not isinstance(relationship, dict) or not isinstance(node, dict):
                continue
            source_id = relationship.get("source")
            target_id = relationship.get("target")
            node_id = node.get("id")
            if (
                not isinstance(source_id, str)
                or not isinstance(target_id, str)
                or node_id not in {source_id, target_id}
            ):
                continue
            if (
                str(node.get("label") or "").lower() == "customer"
                and node_id != customer_id
                and node_id
            ):
                related_customers.add(node_id)
                source_graphs.add(graph_name)

    accounts = sorted(account_ids)
    cases = sorted(case_ids)
    devices = sorted(device_ids)
    other_customers = sorted(related_customers)
    facts: list[str] = []
    if customer_id and accounts:
        facts.append(f"Customer {customer_id} owns accounts {', '.join(accounts)}.")
    if customer_id and cases:
        facts.append(f"The fraud graph associates {customer_id} with case {', '.join(cases)}.")
    if devices:
        if customer_id:
            facts.append(f"Customer {customer_id} is associated with device {', '.join(devices)}.")
        if other_customers:
            facts.append(
                f"Device {', '.join(devices)} is also associated with customer "
                f"{', '.join(other_customers)}."
            )

    return {
        "summary": {
            "customer_id": customer_id,
            "account_ids": accounts,
            "case_ids": cases,
            "device_ids": devices,
            "related_customers": other_customers,
            "source_graphs": sorted(source_graphs),
        },
        "facts": facts,
    }


def process_investigation_graph_results(
    task_input: dict[str, Any],
    execution_output: dict[str, Any],
) -> dict[str, Any]:
    return correlate_investigation_graph_results(
        execution_output.get("results", []),
        customer_id=task_input.get("customer_id"),
    )
