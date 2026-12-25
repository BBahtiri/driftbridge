"""Deterministic W3C SHACL validation gate over RDF 1.1 Turtle mapping graphs."""

from __future__ import annotations

from pathlib import Path

import pyshacl
import rdflib
from pydantic import BaseModel, Field

from driftbridge.core.models import MappingRecord
from driftbridge.registry.rdf_serializer import mapping_record_to_rdf11_turtle

_DEFAULT_SHAPES_PATH = (
    Path(__file__).resolve().parent.parent / "registry" / "shapes" / "mapping_shapes.ttl"
)
_SH_NS = rdflib.Namespace("http://www.w3.org/ns/shacl#")


class ShaclValidationResult(BaseModel):
    """Structured outcome of W3C SHACL validation."""

    conforms: bool
    violation_count: int = Field(default=0, ge=0)
    violations: list[str] = Field(default_factory=list)
    report_text: str = ""


class ShaclValidator:
    """Validates DriftBridge mapping RDF graphs against W3C SHACL shapes."""

    def __init__(self, shapes_path: Path | None = None) -> None:
        self._shapes_path = shapes_path or _DEFAULT_SHAPES_PATH
        self._shapes_graph = rdflib.Graph()
        self._shapes_graph.parse(str(self._shapes_path), format="turtle")

    def validate_turtle(self, data_turtle: str) -> ShaclValidationResult:
        data_graph = rdflib.Graph()
        try:
            data_graph.parse(data=data_turtle, format="turtle")
        except Exception as exc:
            msg = f"Invalid RDF/Turtle syntax rejected before SHACL validation: {exc}"
            return ShaclValidationResult(
                conforms=False,
                violation_count=1,
                violations=[msg],
                report_text=msg,
            )

        conforms, results_graph, results_text = pyshacl.validate(
            data_graph=data_graph,
            shacl_graph=self._shapes_graph,
            inference="none",
            abort_on_first=False,
            advanced=True,
            meta_shacl=False,
        )

        violations: list[str] = []
        if not conforms and isinstance(results_graph, rdflib.Graph):
            for result_node in results_graph.subjects(rdflib.RDF.type, _SH_NS.ValidationResult):
                msgs = list(results_graph.objects(result_node, _SH_NS.resultMessage))
                if msgs:
                    violations.append(str(msgs[0]))
                else:
                    violations.append(f"SHACL constraint violation on {result_node}")

        return ShaclValidationResult(
            conforms=bool(conforms),
            violation_count=len(violations),
            violations=violations,
            report_text=str(results_text),
        )

    def validate_mapping(self, record: MappingRecord) -> ShaclValidationResult:
        turtle = mapping_record_to_rdf11_turtle(record)
        return self.validate_turtle(turtle)
