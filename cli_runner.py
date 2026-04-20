from igna_brain import filter_products, parse_query, recommend
from cua_scraper import (
    SUPPORTED_SITES,
    CURRENCY_SITE_MAP,
    normalize_currency,
    run_scraper,
    sites_for_currency,
)
from reporter import print_table, save_csv


def _normalize_site_input(site_raw: str, allowed_sites: list[str]) -> str | None:
    site = site_raw.strip().lower()
    if not site:
        return None
    if site in allowed_sites:
        return site

    # Accept common typo/prefix cases like "walmar" -> "walmart"
    for allowed in allowed_sites:
        if allowed.startswith(site) or site.startswith(allowed):
            return allowed

    return None


def _ask_int(prompt: str) -> int | None:
    raw = input(prompt).strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        print("Invalid number. Skipping this filter.")
        return None


def _ask_float(prompt: str) -> float | None:
    raw = input(prompt).strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        print("Invalid number. Skipping this filter.")
        return None


def ask_questions() -> dict:
    print("\n" + "=" * 64)
    print(" IGNA Competitive Product Research Agent - CLI")
    print("=" * 64)
    print("Choose a currency to target the right market/sites.")
    print(f"Available currencies: {', '.join(CURRENCY_SITE_MAP.keys())}\n")

    currency_input = input("0) Currency code (default USD): ").strip() or "USD"
    currency = normalize_currency(currency_input)
    allowed_sites = sites_for_currency(currency)
    print(f"Using currency: {currency}")
    print(f"Currency-mapped sites: {', '.join(allowed_sites)}\n")

    product = input("1) Product to research (e.g., laptop, phone, shoes): ").strip() or "laptop"
    max_price = _ask_int(f"2) Max price in {currency} (optional, press Enter to skip): ")
    min_ram_gb = _ask_int("3) Minimum RAM in GB (optional): ")
    min_storage_gb = _ask_int("4) Minimum storage in GB (optional): ")
    min_rating = _ask_float("5) Minimum rating (0-5, optional): ")
    condition = input("6) Condition [new/pre-owned/refurbished/used] (optional): ").strip() or None

    print(f"7) Sites (comma-separated). Allowed for {currency}: {', '.join(allowed_sites)}")
    sites_raw = input("   Enter sites or press Enter for all: ").strip()
    selected_sites = []
    if not sites_raw:
        selected_sites = allowed_sites
    else:
        for token in [s for s in sites_raw.split(",") if s.strip()]:
            normalized = _normalize_site_input(token, allowed_sites)
            if normalized and normalized not in selected_sites:
                selected_sites.append(normalized)

    if not selected_sites:
        print(
            f"No valid sites selected for {currency}. "
            f"Please use one of: {', '.join(allowed_sites)}"
        )
        return ask_questions()

    max_per_site = _ask_int("8) Max products per site (default 8): ") or 8
    top_n = _ask_int("9) Show top N rows (default 10): ") or 10
    strict_filters = (input("10) Strict filtering only? [y/N]: ").strip().lower() or "n") in {"y", "yes"}
    save_report = (input("11) Save CSV report? [Y/n]: ").strip().lower() or "y") in {"y", "yes"}

    query_parts = [product]
    if max_price is not None:
        query_parts.append(f"under {max_price} {currency}")
    if min_ram_gb is not None:
        query_parts.append(f"{min_ram_gb}gb ram")
    if min_storage_gb is not None:
        query_parts.append(f"{min_storage_gb}gb storage")
    if condition:
        query_parts.append(condition)

    return {
        "currency": currency,
        "query": " ".join(query_parts),
        "sites": selected_sites,
        "top_n": top_n,
        "max_per_site": max_per_site,
        "strict_filters": strict_filters,
        "save_report": save_report,
        "product_input": product,
        "manual_overrides": {
            "max_price": max_price,
            "min_ram_gb": min_ram_gb,
            "min_storage_gb": min_storage_gb,
            "min_rating": min_rating,
            "condition": condition,
        },
    }


def run_cli():
    payload = ask_questions()

    print(f"\nProcessing query: {payload['query']}")
    criteria = parse_query(payload["query"])

    for key, value in payload["manual_overrides"].items():
        if value is not None:
            criteria[key] = value

    # Preserve user-entered product phrase even when parser does not classify it.
    criteria["product_raw"] = payload.get("product_input")

    print(f"Criteria: {criteria}")

    requested_sites = payload.get("sites") or SUPPORTED_SITES
    supported_sites = [s for s in requested_sites if s in SUPPORTED_SITES]
    if not supported_sites:
        print(f"No supported sites selected. Use: {', '.join(SUPPORTED_SITES)}")
        return

    print(f"Currency: {payload['currency']}")
    print(f"Sites: {', '.join(supported_sites)}")

    scrape_query = (
        payload.get("product_input")
        or criteria.get("product_raw")
        or criteria.get("product")
        or payload["query"]
    )

    raw_products = run_scraper(
        scrape_query,
        payload["max_per_site"],
        sites=supported_sites,
        currency=payload["currency"],
    )
    print(f"Found {len(raw_products)} raw products")

    filtered = filter_products(raw_products, criteria)
    if payload.get("strict_filters"):
        selected = filtered
    else:
        selected = filtered if filtered else raw_products

    if not payload.get("strict_filters") and not filtered and raw_products:
        print("No strict match found; showing best available raw products.")

    top_pick = recommend(selected)

    if not selected:
        print("No products found. Try a broader query.")
        return

    print_table(selected[: payload["top_n"]], top_pick, currency_code=payload["currency"])

    if payload["save_report"]:
        save_csv(selected)


if __name__ == "__main__":
    run_cli()
