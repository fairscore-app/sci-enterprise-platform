"""
providers/pricing/cloud_pricing.py
====================================
LiveCloudPricing — on-demand cloud instance prices from live provider APIs.

Fetches prices from:
  AWS   — AWS Pricing API via boto3 (pricing:GetProducts, targeted per instance+region)
  Azure — Azure Retail Prices OData API (no auth, targeted OData filter)
  GCP   — Cloud Billing API (GCP_BILLING_API_KEY, SKU-based calculation)
  DO    — DigitalOcean Sizes API (DO_API_TOKEN, tiny response)
"""
from __future__ import annotations

import json
import time
from typing import Optional
import requests as http

from .base import CloudPricingProvider

_TIMEOUT = 25

_STATIC: dict[str, float] = {
    "aws-c5-4xlarge":    0.680,
    "aws-m5-2xlarge":    0.384,
    "azure-d2s-v3":      0.096,
    "azure-d4s-v3":      0.192,
    "gcp-n2-standard-4": 0.19453,
    "do-basic-2vcpu":    0.025,
}

_AWS: dict[str, tuple[str, str]] = {
    "aws-c5-4xlarge": ("c5.4xlarge", "us-east-1"),
    "aws-m5-2xlarge": ("m5.2xlarge", "us-east-1"),
}

_AZURE: dict[str, tuple[str, str]] = {
    "azure-d2s-v3": ("Standard_D2s_v3", "eastus"),
    "azure-d4s-v3": ("Standard_D4s_v3", "eastus"),
}

_GCP: dict[str, tuple[int, float, str, str]] = {
    "gcp-n2-standard-4": (4, 16.0, "us-central1", "N2"),
}

_DO: dict[str, str] = {
    "do-basic-2vcpu": "s-2vcpu-2gb",
}

_AWS_REGION_LOCATION: dict[str, str] = {
    "us-east-1":      "US East (N. Virginia)",
    "us-east-2":      "US East (Ohio)",
    "us-west-1":      "US West (N. California)",
    "us-west-2":      "US West (Oregon)",
    "eu-west-1":      "Europe (Ireland)",
    "eu-west-2":      "Europe (London)",
    "eu-west-3":      "Europe (Paris)",
    "eu-central-1":   "Europe (Frankfurt)",
    "eu-north-1":     "Europe (Stockholm)",
    "ap-southeast-1": "Asia Pacific (Singapore)",
    "ap-southeast-2": "Asia Pacific (Sydney)",
    "ap-northeast-1": "Asia Pacific (Tokyo)",
    "ap-south-1":     "Asia Pacific (Mumbai)",
    "sa-east-1":      "South America (Sao Paulo)",
    "ca-central-1":   "Canada (Central)",
}


class LiveCloudPricing(CloudPricingProvider):
    """
    Maintains a live cache of on-demand cloud instance prices.
    Pre-seeded with static fallbacks so get_price() always returns a value.
    """

    def __init__(self) -> None:
        self._cache: dict[str, float | None]  = dict(_STATIC)
        self._cache_sources: dict[str, str]   = {k: "static" for k in _STATIC}
        self._cache_ts: float                 = 0.0
        self._regional_cache: dict[tuple[str, str], float] = {}
        self._gcp_skus_cache: list            = []
        self._aws_key:    str                 = ""
        self._aws_secret: str                 = ""

    @property
    def source_label(self) -> str:
        return "live-cloud-pricing"

    def health_check(self) -> bool:
        return self._cache_ts > 0

    def get_price(self, server_key: str) -> Optional[float]:
        return self._cache.get(server_key)

    def get_source(self, server_key: str) -> str:
        return self._cache_sources.get(server_key, "unknown")

    def cache_ts(self) -> float:
        return self._cache_ts

    def get_price_for_region(self, server_key: str, region: str) -> Optional[float]:
        cache_key = (server_key, region)
        if cache_key in self._regional_cache:
            return self._regional_cache[cache_key]

        price: Optional[float] = None

        if server_key in _GCP:
            vcpus, ram_gb, _, family = _GCP[server_key]
            price = self._gcp_price_for_region(vcpus, ram_gb, region, family)

        elif server_key in _AWS:
            itype, default_region = _AWS[server_key]
            if region == default_region:
                price = self.get_price(server_key)
            else:
                location = _AWS_REGION_LOCATION.get(region)
                if location:
                    price = self._aws_boto3_price(itype, location)

        elif server_key in _AZURE:
            sku, default_region = _AZURE[server_key]
            if region == default_region:
                price = self.get_price(server_key)
            else:
                price = _azure_odata_price(sku, region)

        elif server_key in _DO:
            price = self.get_price(server_key)

        if price is not None:
            self._regional_cache[cache_key] = price
            print(f"[pricing] regional cache: {server_key}@{region} = ${price:.4f}/hr", flush=True)

        return price

    def cache_summary(self) -> dict:
        return {
            "prices":            {k: v for k, v in self._cache.items() if v is not None},
            "sources":           dict(self._cache_sources),
            "last_refreshed_ts": self._cache_ts,
        }

    def refresh(
        self,
        do_token:   str = "",
        gcp_key:    str = "",
        aws_key:    str = "",
        aws_secret: str = "",
    ) -> dict:
        """
        Blocking refresh: fetch live prices from all providers.
        Falls back to static on any per-provider failure.
        """
        self._aws_key    = aws_key
        self._aws_secret = aws_secret

        new_cache: dict[str, float | None] = dict(_STATIC)
        new_sources: dict[str, str]        = {k: "static" for k in _STATIC}

        for skey, price in self._fetch_azure().items():
            new_cache[skey]   = price
            new_sources[skey] = "azure-live"

        for skey, price in self._fetch_do(do_token).items():
            new_cache[skey]   = price
            new_sources[skey] = "do-live"

        for skey, price in self._fetch_gcp(gcp_key).items():
            new_cache[skey]   = price
            new_sources[skey] = "gcp-live"

        aws_source = "aws-boto3-live" if (aws_key and aws_secret) else "aws-bulk-live"
        for skey, price in self._fetch_aws(aws_key, aws_secret).items():
            new_cache[skey]   = price
            new_sources[skey] = aws_source

        self._cache         = new_cache
        self._cache_sources = new_sources
        self._cache_ts      = time.time()

        live = sum(1 for s in new_sources.values() if s != "static")
        print(f"[pricing] refresh complete: {live}/{len(new_sources)} live prices", flush=True)

        return {
            "sources":      new_sources,
            "prices":       {k: v for k, v in new_cache.items() if v is not None},
            "live_count":   live,
            "static_count": len(new_sources) - live,
            "ts":           self._cache_ts,
        }

    # ── AWS ───────────────────────────────────────────────────────────────────

    def _fetch_aws(self, aws_key: str = "", aws_secret: str = "") -> dict[str, float]:
        if aws_key and aws_secret:
            return self._fetch_aws_boto3(aws_key, aws_secret)
        return _fetch_aws_bulk()

    def _fetch_aws_boto3(self, aws_key: str, aws_secret: str) -> dict[str, float]:
        try:
            import boto3
            client = boto3.client(
                "pricing",
                region_name="us-east-1",
                aws_access_key_id=aws_key,
                aws_secret_access_key=aws_secret,
            )
        except Exception as exc:
            print(f"[pricing] AWS boto3 init failed: {exc}", flush=True)
            return _fetch_aws_bulk()

        result: dict[str, float] = {}
        for skey, (itype, region) in _AWS.items():
            location = _AWS_REGION_LOCATION.get(region)
            if not location:
                continue
            try:
                resp = client.get_products(
                    ServiceCode="AmazonEC2",
                    Filters=[
                        {"Type": "TERM_MATCH", "Field": "instanceType",    "Value": itype},
                        {"Type": "TERM_MATCH", "Field": "location",        "Value": location},
                        {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
                        {"Type": "TERM_MATCH", "Field": "tenancy",         "Value": "Shared"},
                        {"Type": "TERM_MATCH", "Field": "preInstalledSw",  "Value": "NA"},
                        {"Type": "TERM_MATCH", "Field": "capacitystatus",  "Value": "Used"},
                    ],
                    FormatVersion="aws_v1",
                    MaxResults=5,
                )
                for item_str in resp.get("PriceList", []):
                    item  = json.loads(item_str)
                    terms = item.get("terms", {}).get("OnDemand", {})
                    for offer in terms.values():
                        for dim in offer.get("priceDimensions", {}).values():
                            if dim.get("unit") == "Hrs":
                                p = float(dim["pricePerUnit"]["USD"])
                                if p > 0:
                                    result[skey] = p
                                    print(f"[pricing] AWS {skey} ({itype} @ {region}): ${p:.4f}/hr (boto3-live)", flush=True)
                                    break
                        if skey in result:
                            break
            except Exception as exc:
                print(f"[pricing] AWS {skey} boto3 failed: {exc}", flush=True)

        return result

    def _aws_boto3_price(self, itype: str, location: str) -> Optional[float]:
        if not (self._aws_key and self._aws_secret):
            return None
        try:
            import boto3
            client = boto3.client(
                "pricing", region_name="us-east-1",
                aws_access_key_id=self._aws_key,
                aws_secret_access_key=self._aws_secret,
            )
            resp = client.get_products(
                ServiceCode="AmazonEC2",
                Filters=[
                    {"Type": "TERM_MATCH", "Field": "instanceType",    "Value": itype},
                    {"Type": "TERM_MATCH", "Field": "location",        "Value": location},
                    {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
                    {"Type": "TERM_MATCH", "Field": "tenancy",         "Value": "Shared"},
                    {"Type": "TERM_MATCH", "Field": "preInstalledSw",  "Value": "NA"},
                    {"Type": "TERM_MATCH", "Field": "capacitystatus",  "Value": "Used"},
                ],
                FormatVersion="aws_v1", MaxResults=5,
            )
            for item_str in resp.get("PriceList", []):
                item = json.loads(item_str)
                for offer in item.get("terms", {}).get("OnDemand", {}).values():
                    for dim in offer.get("priceDimensions", {}).values():
                        if dim.get("unit") == "Hrs":
                            p = float(dim["pricePerUnit"]["USD"])
                            if p > 0:
                                return p
        except Exception as exc:
            print(f"[pricing] AWS boto3 regional {itype}@{location} failed: {exc}", flush=True)
        return None

    # ── GCP ───────────────────────────────────────────────────────────────────

    def _fetch_gcp(self, api_key: str) -> dict[str, float]:
        if not api_key:
            return {}

        service_id = "6F81-5844-456A"
        all_skus: list[dict] = []
        page_token: Optional[str] = None

        try:
            while True:
                params: dict = {"key": api_key, "currencyCode": "USD", "pageSize": 5000}
                if page_token:
                    params["pageToken"] = page_token
                resp = http.get(
                    f"https://cloudbilling.googleapis.com/v1/services/{service_id}/skus",
                    params=params, timeout=_TIMEOUT,
                )
                resp.raise_for_status()
                body = resp.json()
                all_skus.extend(body.get("skus", []))
                page_token = body.get("nextPageToken")
                if not page_token:
                    break
            self._gcp_skus_cache = all_skus
            print(f"[pricing] GCP: fetched {len(all_skus)} SKUs", flush=True)
        except Exception as exc:
            print(f"[pricing] GCP SKU fetch failed: {exc}", flush=True)
            return {}

        result: dict[str, float] = {}
        for skey, (vcpus, ram_gb, region, family) in _GCP.items():
            price = self._gcp_price_for_region(vcpus, ram_gb, region, family)
            if price is not None:
                result[skey] = price
                print(f"[pricing] GCP {skey}: ${price:.5f}/hr", flush=True)
            else:
                print(f"[pricing] GCP {skey}: incomplete SKU data, fallback", flush=True)

        return result

    def _gcp_price_for_region(
        self, vcpus: int, ram_gb: float, region: str, family: str
    ) -> Optional[float]:
        if not self._gcp_skus_cache:
            return None
        vcpu_price: Optional[float] = None
        ram_price:  Optional[float] = None
        fam = family.upper()
        for sku in self._gcp_skus_cache:
            if sku.get("category", {}).get("usageType") != "OnDemand":
                continue
            regions = sku.get("serviceRegions", [])
            if regions and region not in regions:
                continue
            desc = sku.get("description", "")
            if vcpu_price is None and f"{fam} Instance Core" in desc:
                vcpu_price = _gcp_sku_price(sku)
            elif ram_price is None and f"{fam} Instance Ram" in desc:
                ram_price = _gcp_sku_price(sku)
            if vcpu_price is not None and ram_price is not None:
                break
        if vcpu_price is not None and ram_price is not None:
            return vcpus * vcpu_price + ram_gb * ram_price
        return None

    # ── Azure ─────────────────────────────────────────────────────────────────

    def _fetch_azure(self) -> dict[str, float]:
        result: dict[str, float] = {}
        for skey, (sku, region) in _AZURE.items():
            price = _azure_odata_price(sku, region)
            if price is not None:
                result[skey] = price
                print(f"[pricing] Azure {skey} ({sku}): ${price:.4f}/hr (live)", flush=True)
            else:
                print(f"[pricing] Azure {skey} failed", flush=True)
        return result

    # ── DigitalOcean ──────────────────────────────────────────────────────────

    def _fetch_do(self, do_token: str) -> dict[str, float]:
        if not do_token:
            return {}
        try:
            resp = http.get(
                "https://api.digitalocean.com/v2/sizes",
                headers={"Authorization": f"Bearer {do_token}"},
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            sizes  = {s["slug"]: s for s in resp.json().get("sizes", [])}
            result: dict[str, float] = {}
            for skey, slug in _DO.items():
                if slug in sizes:
                    price = float(sizes[slug]["price_hourly"])
                    result[skey] = price
                    print(f"[pricing] DO {skey} ({slug}): ${price:.5f}/hr (live)", flush=True)
                else:
                    print(f"[pricing] DO {skey}: slug '{slug}' not found in sizes", flush=True)
            return result
        except Exception as exc:
            print(f"[pricing] DO fetch failed: {exc}", flush=True)
            return {}


# ── Module-level pure helpers (no state) ─────────────────────────────────────

def _gcp_sku_price(sku: dict) -> Optional[float]:
    info = sku.get("pricingInfo", [])
    if not info:
        return None
    tiers = info[0].get("pricingExpression", {}).get("tieredRates", [])
    if not tiers:
        return None
    up = tiers[0].get("unitPrice", {})
    return _nanos_to_usd(str(up.get("units", "0")), int(up.get("nanos", 0)))


def _nanos_to_usd(units: str, nanos: int) -> float:
    return float(units or 0) + nanos / 1_000_000_000.0


def _azure_odata_price(sku: str, region: str) -> Optional[float]:
    url    = "https://prices.azure.com/api/retail/prices"
    params = {
        "$filter": (
            f"serviceName eq 'Virtual Machines'"
            f" and armSkuName eq '{sku}'"
            f" and armRegionName eq '{region}'"
            f" and priceType eq 'Consumption'"
        )
    }
    try:
        resp = http.get(url, params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        for item in resp.json().get("Items", []):
            name     = item.get("productName", "").lower()
            sku_name = item.get("skuName", "").lower()
            if "windows" not in name and "spot" not in sku_name and "low priority" not in sku_name:
                return float(item["retailPrice"])
    except Exception as exc:
        print(f"[pricing] Azure OData regional {sku}@{region} failed: {exc}", flush=True)
    return None


def _fetch_aws_bulk() -> dict[str, float]:
    """Fallback: download AWS bulk pricing JSON per region (~60MB, slow)."""
    by_region: dict[str, dict[str, str]] = {}
    for skey, (itype, region) in _AWS.items():
        by_region.setdefault(region, {})[skey] = itype

    result: dict[str, float] = {}
    for region, targets in by_region.items():
        url = (
            f"https://pricing.us-east-1.amazonaws.com"
            f"/offers/v1.0/aws/AmazonEC2/current/{region}/index.json"
        )
        print(f"[pricing] AWS {region}: fetching bulk JSON (may take 15-30s)…", flush=True)
        try:
            resp = http.get(url, timeout=_TIMEOUT, headers={"Accept-Encoding": "gzip, deflate"})
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"[pricing] AWS {region} bulk failed: {exc}", flush=True)
            continue

        products  = data.get("products", {})
        terms_od  = data.get("terms", {}).get("OnDemand", {})
        itype_to_key = {v: k for k, v in targets.items()}
        type_sku: dict[str, str] = {}

        for sku_id, prod in products.items():
            if prod.get("productFamily") != "Compute Instance":
                continue
            a     = prod.get("attributes", {})
            itype = a.get("instanceType", "")
            if (itype in itype_to_key
                    and a.get("operatingSystem") == "Linux"
                    and a.get("tenancy")          == "Shared"
                    and a.get("capacitystatus")   == "Used"
                    and a.get("preInstalledSw")   == "NA"):
                type_sku[itype] = sku_id

        for itype, sku_id in type_sku.items():
            for offer in terms_od.get(sku_id, {}).values():
                for dim in offer.get("priceDimensions", {}).values():
                    if dim.get("unit") == "Hrs":
                        try:
                            p    = float(dim["pricePerUnit"]["USD"])
                            skey = itype_to_key[itype]
                            if p > 0:
                                result[skey] = p
                                print(f"[pricing] AWS {skey} ({itype}): ${p:.4f}/hr (bulk-live)", flush=True)
                        except (KeyError, ValueError, TypeError):
                            pass

    return result
