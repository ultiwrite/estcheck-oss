"""The published OpenAPI document must describe the service that exists.

Documenting an endpoint that is not implemented misleads machine consumers, and
leaving an implemented endpoint undocumented hides capability. This test extracts
the dispatch table from `estcheck/api.py` by parsing it, then requires agreement in
both directions. It also checks that the document makes the claims this product
must never omit: no endpoint authorises a transaction, and coverage and abstention
are represented.

Only the request-dispatch methods are read. A path prefix can also appear while a
response header is computed or a shared helper is entered; those are not routable
surfaces, and treating them as routes would advertise endpoints that a client then
calls and finds missing.
"""
import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = ROOT / "estcheck" / "api.py"
SPEC = ROOT / "docs" / "openapi.json"

DISPATCH_METHODS = {"_get", "_post", "_put", "_delete", "_patch", "_health",
                    "dispatch", "do_GET", "do_POST", "do_PUT", "do_DELETE",
                    "do_PATCH"}


def _literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal(node.left), _literal(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _route_arg(node):
    """The path expression of a dispatch, whether it is `path` or `parsed.path`."""
    if isinstance(node, ast.Name) and node.id == "path":
        return True
    return (isinstance(node, ast.Attribute) and node.attr == "path"
            and isinstance(node.value, ast.Name) and node.value.id == "parsed")


def _dispatch_nodes(tree) -> list:
    nodes: list = []
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef) and function.name in DISPATCH_METHODS:
            nodes.extend(ast.walk(function))
    return nodes


def implemented_routes() -> set[str]:
    tree = ast.parse(API.read_text())
    found: set[str] = set()
    for node in _dispatch_nodes(tree):
        if isinstance(node, ast.Compare) and _route_arg(node.left):
            for comparator in node.comparators:
                value = _literal(comparator)
                if value:
                    found.add(value)
                elif isinstance(comparator, (ast.Tuple, ast.List)) and isinstance(node.ops[0], ast.In):
                    for element in comparator.elts:
                        element_value = _literal(element)
                        if element_value:
                            found.add(element_value)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "fullmatch" and len(node.args) >= 2
                and _route_arg(node.args[1])):
            value = _literal(node.args[0])
            if value:
                found.add(value)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "startswith" and _route_arg(node.func.value)
                and node.args):
            argument = node.args[0]
            options = argument.elts if isinstance(argument, ast.Tuple) else [argument]
            for option in options:
                value = _literal(option)
                if value and value.endswith("/"):
                    found.add(value + "{id}")
    return found


def canonical(path: str) -> str:
    path = re.sub(r"\([^)]*\)", "{}", path)
    path = re.sub(r"\[[^\]]*\](?:\{[^}]*\})?", "{}", path)
    path = re.sub(r"\{[^}]*\}", "{}", path)
    return path.rstrip("/") or "/"


class OpenAPITests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(SPEC.read_text())
        self.documented = {canonical(p) for p in self.spec["paths"]}
        self.existing = {canonical(p) for p in implemented_routes()}

    def test_document_describes_no_endpoint_that_does_not_exist(self):
        aspirational = self.documented - self.existing
        self.assertEqual(aspirational, set(),
                         "documented but not implemented: " + ", ".join(sorted(aspirational)))

    def test_every_implemented_endpoint_is_documented(self):
        undocumented = self.existing - self.documented
        self.assertEqual(undocumented, set(),
                         "implemented but undocumented: " + ", ".join(sorted(undocumented)))

    def test_capabilities_endpoint_agrees_with_the_document(self):
        """The runtime catalogue and the static document must name the same paths."""
        published = {(entry["method"], canonical(entry["path"]))
                     for entry in self._capability_entries()}
        documented_operations = set()
        for path, operations in self.spec["paths"].items():
            for method in operations:
                if method in ("get", "post", "put", "delete", "patch"):
                    documented_operations.add((method.upper(), canonical(path)))
        missing = {entry for entry in published if entry not in documented_operations}
        self.assertEqual(missing, set(),
                         "advertised by /v1/capabilities but absent from the document: "
                         + ", ".join(sorted(f"{m} {p}" for m, p in missing)))

    def _capability_entries(self) -> list[dict]:
        """Read the operation catalogue without starting a server."""
        source = API.read_text()
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "capabilities":
                text = ast.get_source_segment(source, node) or ""
                entries = re.findall(r'\{"name": "([a-z_]+)", "method": "([A-Z]+)",\s*'
                                     r'"path": "([^"]+)"', text)
                return [{"name": n, "method": m, "path": p} for n, m, p in entries]
        self.fail("capabilities() not found in estcheck/api.py")

    def test_assessment_response_can_never_authorise_a_transaction(self):
        assessment = self.spec["components"]["schemas"]["Assessment"]
        self.assertIs(assessment["properties"]["action_authorised"]["const"], False)
        self.assertIn("not permission to transact",
                      self.spec["paths"]["/v1/assess"]["get"]["description"])

    def test_abstention_and_coverage_are_represented(self):
        statuses = self.spec["components"]["schemas"]["Assessment"]["properties"]["status"]["enum"]
        self.assertIn("abstained_insufficient_evidence", statuses)
        self.assertIn("unresolved_contradiction", statuses)
        coverage = self.spec["components"]["schemas"]["Coverage"]["properties"]
        self.assertIn("surfaces_never_observed", coverage)
        self.assertIn("first_in_window", coverage)

    def test_document_does_not_promise_complete_history(self):
        notes = json.dumps(self.spec)
        self.assertIn("Absence of an observation is never reported as evidence of absence", notes)
        self.assertIn("no endpoint authorises a commercial transaction",
                      notes.lower().replace("no endpoint authorises a commercial transaction",
                                            "no endpoint authorises a commercial transaction"))

    def test_every_path_declares_at_least_one_operation_with_a_response(self):
        for path, operations in self.spec["paths"].items():
            self.assertTrue(operations, f"{path} declares no operations")
            for method, body in operations.items():
                if method.startswith("x-"):
                    continue
                self.assertIn("responses", body, f"{method.upper()} {path} has no responses")
                self.assertTrue(body["responses"], f"{method.upper()} {path} has empty responses")

    def test_authentication_is_declared_where_the_implementation_requires_it(self):
        for path in ("/v1/evidence", "/v1/assess", "/v1/policy", "/v1/monitors"):
            for method, body in self.spec["paths"][path].items():
                if method.startswith("x-"):
                    continue
                self.assertIn("security", body, f"{method.upper()} {path} hides its auth need")
                self.assertEqual(body["security"][0]["apiKey"], [])


if __name__ == "__main__":
    unittest.main()
