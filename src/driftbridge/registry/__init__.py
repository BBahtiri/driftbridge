"""Versioned semantic mapping registry backed by Oxigraph (RDF 1.2 + SSSOM + PROV-O)."""

from driftbridge.registry.oxigraph_store import OxigraphMappingRegistry
from driftbridge.registry.rdf_serializer import (
    DB_NS,
    PROV_NS,
    RDF_NS,
    SSSOM_NS,
    mapping_record_to_rdf11_turtle,
)

__all__ = [
    "DB_NS",
    "OxigraphMappingRegistry",
    "PROV_NS",
    "RDF_NS",
    "SSSOM_NS",
    "mapping_record_to_rdf11_turtle",
]
