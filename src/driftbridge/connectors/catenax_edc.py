"""Catena-X / Eclipse Dataspace Components (EDC) v3 dataspace connector with SAMM 2.2.0 & ⊥ safety."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field

from driftbridge.adapters.samm_catenax import SammAspectAdapter
from driftbridge.connectors.base import ConnectorOutcome, SidecarTarget


class EdcNegotiationError(RuntimeError):
    """Raised when EDC v3 catalog discovery, contract negotiation, or EDR acquisition fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class EndpointDataReference:
    """Ephemeral EDC v3 Endpoint Data Reference (EDR); auth_code is always redacted in repr/str."""

    transfer_process_id: str
    asset_id: str
    endpoint: str
    auth_key: str = "Authorization"
    auth_code: str = ""
    agreement_id: str = ""
    expires_at: str | None = None

    def __repr__(self) -> str:
        return (
            f"EndpointDataReference(transfer_process_id={self.transfer_process_id!r}, "
            f"asset_id={self.asset_id!r}, endpoint={self.endpoint!r}, "
            f"auth_key={self.auth_key!r}, auth_code='***REDACTED***', "
            f"agreement_id={self.agreement_id!r})"
        )

    def __str__(self) -> str:
        return repr(self)


class EdcAssetBinding(BaseModel):
    """Binds a Catena-X EDC asset and SAMM Aspect property to a DriftBridge mapping."""

    mapping_id: str
    asset_id: str
    counter_party_address: str
    counter_party_id: str
    property_name: str
    target_unit: str
    include_unit_tag: bool = False
    reference_signals: dict[str, float] = Field(default_factory=dict)


class CatenaXEdcConnector:
    """EDC v3 Management API & Data Plane HTTP Pull client feeding Catena-X SAMM Aspects into DriftBridge."""

    def __init__(
        self,
        *,
        management_url: str,
        target: SidecarTarget,
        api_key: str | None = None,
        api_key_header: str = "X-Api-Key",
        timeout_s: float = 15.0,
        client: httpx.Client | None = None,
        samm_adapter: SammAspectAdapter | None = None,
        negotiation_poll_interval_s: float = 0.05,
        max_negotiation_polls: int = 20,
    ) -> None:
        self.management_url = management_url.rstrip("/")
        self.target = target
        self._api_key = api_key
        self._api_key_header = api_key_header
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s)
        self.samm = samm_adapter or SammAspectAdapter()
        self.negotiation_poll_interval_s = negotiation_poll_interval_s
        self.max_negotiation_polls = max_negotiation_polls
        self._edr_cache: dict[str, EndpointDataReference] = {}

    def __repr__(self) -> str:
        return (
            f"CatenaXEdcConnector(management_url={self.management_url!r}, "
            f"api_key={'***REDACTED***' if self._api_key else None!r}, "
            f"cached_edrs={len(self._edr_cache)})"
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> CatenaXEdcConnector:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _mgmt_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers[self._api_key_header] = self._api_key
        return headers

    def request_catalog(
        self,
        *,
        counter_party_address: str,
        counter_party_id: str,
        asset_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query the provider EDC v3 DCAT catalog via Management API `/v3/catalog/request`."""
        payload: dict[str, Any] = {
            "@context": {"@vocab": "https://w3id.org/edc/v0.0.1/ns/"},
            "@type": "CatalogRequest",
            "counterPartyAddress": counter_party_address,
            "counterPartyId": counter_party_id,
            "protocol": "dataspace-protocol-http",
        }
        if asset_id is not None:
            payload["querySpec"] = {
                "filterExpression": [
                    {
                        "operandLeft": "https://w3id.org/edc/v0.0.1/ns/id",
                        "operator": "=",
                        "operandRight": asset_id,
                    }
                ]
            }
        resp = self._client.post(
            f"{self.management_url}/v3/catalog/request",
            json=payload,
            headers=self._mgmt_headers(),
        )
        if resp.status_code >= 400:
            raise EdcNegotiationError(
                f"EDC catalog request failed with HTTP {resp.status_code}."
            )
        doc = resp.json()
        datasets = doc.get("dcat:dataset", [])
        if isinstance(datasets, dict):
            return [datasets]
        if isinstance(datasets, list):
            return [d for d in datasets if isinstance(d, dict)]
        return []

    def negotiate_contract(
        self,
        *,
        counter_party_address: str,
        counter_party_id: str,
        asset_id: str,
        offer_id: str,
        policy: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """Initiate and poll an EDC v3 contract negotiation until FINALIZED; fails closed on TERMINATED."""
        offer_policy = dict(policy or {})
        offer_policy["@id"] = offer_id
        offer_policy.setdefault("@type", "odrl:Offer")
        offer_policy.setdefault("assigner", counter_party_id)
        offer_policy.setdefault("target", asset_id)

        req_body = {
            "@context": {"@vocab": "https://w3id.org/edc/v0.0.1/ns/"},
            "@type": "ContractRequest",
            "counterPartyAddress": counter_party_address,
            "counterPartyId": counter_party_id,
            "protocol": "dataspace-protocol-http",
            "policy": offer_policy,
        }
        start_resp = self._client.post(
            f"{self.management_url}/v3/contractnegotiations",
            json=req_body,
            headers=self._mgmt_headers(),
        )
        if start_resp.status_code >= 400:
            raise EdcNegotiationError(
                f"EDC contract negotiation initiation failed with HTTP {start_resp.status_code}."
            )
        neg_id = str(start_resp.json().get("@id", ""))
        if not neg_id:
            raise EdcNegotiationError("EDC contract negotiation response missing @id.")

        for _ in range(self.max_negotiation_polls):
            poll_resp = self._client.get(
                f"{self.management_url}/v3/contractnegotiations/{neg_id}",
                headers=self._mgmt_headers(),
            )
            if poll_resp.status_code >= 400:
                raise EdcNegotiationError(
                    f"EDC contract negotiation status poll failed with HTTP {poll_resp.status_code}."
                )
            status_doc = poll_resp.json()
            state = str(status_doc.get("state", "")).upper()
            if state == "FINALIZED":
                agreement_id = str(status_doc.get("contractAgreementId", ""))
                if not agreement_id:
                    raise EdcNegotiationError("FINALIZED EDC negotiation missing contractAgreementId.")
                return neg_id, agreement_id
            if state in ("TERMINATED", "FAILED", "ERROR"):
                detail = str(status_doc.get("errorDetail", "unknown"))
                raise EdcNegotiationError(
                    f"EDC contract negotiation {neg_id!r} reached {state}: {detail}"
                )
            if self.negotiation_poll_interval_s > 0:
                time.sleep(self.negotiation_poll_interval_s)

        raise EdcNegotiationError(
            f"EDC contract negotiation {neg_id!r} did not finalize within {self.max_negotiation_polls} polls."
        )

    def fetch_edr(
        self,
        *,
        asset_id: str,
        agreement_id: str,
        counter_party_address: str,
        counter_party_id: str,
    ) -> EndpointDataReference:
        """Initiate an EDC v3 EDR transfer and resolve the DataAddress endpoint & auth token."""
        init_body = {
            "@context": {"@vocab": "https://w3id.org/edc/v0.0.1/ns/"},
            "@type": "TransferRequest",
            "assetId": asset_id,
            "contractId": agreement_id,
            "counterPartyAddress": counter_party_address,
            "counterPartyId": counter_party_id,
            "protocol": "dataspace-protocol-http",
            "transferType": "HttpData-PULL",
        }
        init_resp = self._client.post(
            f"{self.management_url}/v3/edrs",
            json=init_body,
            headers=self._mgmt_headers(),
        )
        if init_resp.status_code >= 400:
            raise EdcNegotiationError(
                f"EDC EDR request failed with HTTP {init_resp.status_code}."
            )
        transfer_id = str(init_resp.json().get("@id", ""))
        if not transfer_id:
            raise EdcNegotiationError("EDC EDR initiation response missing @id.")

        addr_resp = self._client.get(
            f"{self.management_url}/v3/edrs/{transfer_id}/dataaddress",
            headers=self._mgmt_headers(),
        )
        if addr_resp.status_code >= 400:
            raise EdcNegotiationError(
                f"EDC EDR DataAddress retrieval failed with HTTP {addr_resp.status_code}."
            )
        addr = addr_resp.json()
        endpoint = str(addr.get("endpoint", ""))
        if not endpoint:
            raise EdcNegotiationError("EDC EDR DataAddress missing endpoint.")
        return EndpointDataReference(
            transfer_process_id=transfer_id,
            asset_id=asset_id,
            endpoint=endpoint,
            auth_key=str(addr.get("authKey", "Authorization")),
            auth_code=str(addr.get("authCode", "")),
            agreement_id=agreement_id,
        )

    def acquire_edr(
        self,
        binding: EdcAssetBinding,
        *,
        force_refresh: bool = False,
    ) -> EndpointDataReference:
        """Return a cached EDR for `binding.asset_id`, or run Catalog -> Negotiation -> EDR acquisition."""
        if not force_refresh and binding.asset_id in self._edr_cache:
            return self._edr_cache[binding.asset_id]

        datasets = self.request_catalog(
            counter_party_address=binding.counter_party_address,
            counter_party_id=binding.counter_party_id,
            asset_id=binding.asset_id,
        )
        dataset = next(
            (d for d in datasets if str(d.get("@id", "")) == binding.asset_id),
            datasets[0] if datasets else None,
        )
        if dataset is None:
            raise EdcNegotiationError(
                f"Asset {binding.asset_id!r} not found in provider EDC catalog."
            )

        raw_policy = dataset.get("odrl:hasPolicy")
        policy = raw_policy[0] if isinstance(raw_policy, list) and raw_policy else raw_policy
        if not isinstance(policy, dict) or not policy.get("@id"):
            raise EdcNegotiationError(
                f"Catalog dataset {binding.asset_id!r} missing valid odrl:hasPolicy offer."
            )

        _, agreement_id = self.negotiate_contract(
            counter_party_address=binding.counter_party_address,
            counter_party_id=binding.counter_party_id,
            asset_id=binding.asset_id,
            offer_id=str(policy["@id"]),
            policy=policy,
        )
        edr = self.fetch_edr(
            asset_id=binding.asset_id,
            agreement_id=agreement_id,
            counter_party_address=binding.counter_party_address,
            counter_party_id=binding.counter_party_id,
        )
        self._edr_cache[binding.asset_id] = edr
        return edr

    def fetch_aspect_payload(self, edr: EndpointDataReference) -> dict[str, Any]:
        """Pull the Catena-X SAMM 2.2.0 Aspect JSON from the provider Data Plane using the EDR token."""
        headers = {edr.auth_key: edr.auth_code} if edr.auth_code else {}
        resp = self._client.get(edr.endpoint, headers=headers)
        if resp.status_code >= 400:
            raise EdcNegotiationError(
                f"EDC Data Plane aspect pull failed with HTTP {resp.status_code}.",
                status_code=resp.status_code,
            )
        doc = resp.json()
        if not isinstance(doc, dict):
            raise EdcNegotiationError("EDC Data Plane returned non-object SAMM aspect payload.")
        return doc

    def poll_binding(
        self,
        binding: EdcAssetBinding,
        *,
        auto_repair: bool = True,
        reference_signals: dict[str, float] | None = None,
        traceparent: str | None = None,
        force_edr_refresh: bool = False,
    ) -> tuple[ConnectorOutcome, dict[str, Any]]:
        """Pull SAMM Aspect via EDC v3, translate/quarantine via DriftBridge, and wrap consumer Aspect JSON."""
        edr = self.acquire_edr(binding, force_refresh=force_edr_refresh)
        try:
            aspect_payload = self.fetch_aspect_payload(edr)
        except EdcNegotiationError as exc:
            if not force_edr_refresh and exc.status_code in (401, 403):
                self._edr_cache.pop(binding.asset_id, None)
                edr = self.acquire_edr(binding, force_refresh=True)
                aspect_payload = self.fetch_aspect_payload(edr)
            else:
                raise
        refs = dict(binding.reference_signals)
        if reference_signals:
            refs.update(reference_signals)

        obs = self.samm.extract_observation(
            aspect_payload,
            property_name=binding.property_name,
            mapping_id=binding.mapping_id,
            reference_signals=refs,
            include_unit_tag=binding.include_unit_tag,
        )
        outcome = self.target.translate(obs, auto_repair=auto_repair, traceparent=traceparent)
        quarantined = outcome.quarantined or outcome.value is None
        prop_val: Any = outcome.sentinel_json_ld if quarantined else outcome.value
        consumer_aspect: dict[str, Any] = {
            "catenaXId": aspect_payload.get("catenaXId"),
            "aspectUrn": aspect_payload.get("aspectUrn"),
            "sammVersion": aspect_payload.get("sammVersion"),
            "semanticStatus": "QUARANTINED_BOTTOM" if quarantined else "ACTIVE",
            "traceparent": outcome.traceparent,
            "properties": {
                binding.property_name: {
                    "value": prop_val,
                    "unit": binding.target_unit,
                }
            },
        }
        return outcome, consumer_aspect
