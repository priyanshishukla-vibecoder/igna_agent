import re


# igna_brain.py

def parse_query(query: str) -> dict:
    """
    Converts a natural language query into structured search criteria.
    For the POC, we keep this simple with keyword extraction.
    In production, you'd use an LLM (like Claude) here.
    """
    criteria = {
        "product": None,
        "max_price": None,
        "min_ram_gb": None,
        "min_storage_gb": None,
        "sites": ["amazon", "ebay"]  # default sites for POC
    }

    query_lower = query.lower()

    # Extract product type
    for keyword in ["smartphone", "laptop", "tablet", "phone"]:
        if keyword in query_lower:
            criteria["product"] = keyword
            break

    # Extract max price (looks for "under $X" or "below $X")
    import re
    price_match = re.search(r'(?:under|below|max|less than)\s*\$?(\d+)', query_lower)
    if price_match:
        criteria["max_price"] = int(price_match.group(1))

    # Extract RAM requirement
    ram_match = re.search(r'(\d+)\s*gb\s*(?:of\s*)?ram', query_lower)
    if ram_match:
        criteria["min_ram_gb"] = int(ram_match.group(1))

    # Extract storage requirement
    storage_match = re.search(r'(\d+)\s*gb\s*(?:of\s*)?storage', query_lower)
    if storage_match:
        criteria["min_storage_gb"] = int(storage_match.group(1))

    return criteria


def filter_products(products: list, criteria: dict) -> list:
    """Filters and ranks products against user criteria."""
    filtered = []

    requested_product = (criteria.get("product_raw") or criteria.get("product") or "").strip().lower()
    base_tokens = [t for t in re.split(r"\s+", requested_product) if len(t) >= 3]
    product_tokens = []
    for token in base_tokens:
        if token not in product_tokens:
            product_tokens.append(token)
        if token.endswith("s") and len(token) > 3:
            singular = token[:-1]
            if singular not in product_tokens:
                product_tokens.append(singular)
        else:
            plural = token + "s"
            if plural not in product_tokens:
                product_tokens.append(plural)

    def _extract_gb(text: str, label: str) -> int | None:
        if not text:
            return None
        match = re.search(rf"(\d+(?:\.\d+)?)\s*(tb|gb)\s*(?:{label})", text)
        if not match:
            return None
        value = float(match.group(1))
        unit = match.group(2)
        return int(value * 1024) if unit == "tb" else int(value)

    for p in products:
        combined_text = f"{p.get('name', '')} {p.get('specs', '')}".lower()

        # Product relevance filter
        if product_tokens:
            if not any(token in combined_text for token in product_tokens):
                continue

        # Price filter
        if criteria.get("max_price") is not None and p.get("price") is not None:
            if p["price"] > criteria["max_price"]:
                continue

        # Minimum rating filter
        if criteria.get("min_rating") is not None and p.get("rating") is not None:
            if p["rating"] < criteria["min_rating"]:
                continue

        # Condition filter
        if criteria.get("condition"):
            requested_condition = str(criteria["condition"]).lower()
            if requested_condition not in str(p.get("condition", "")).lower():
                continue

        # RAM filter
        if criteria.get("min_ram_gb") is not None:
            ram_value = _extract_gb(combined_text, r"ram|memory")
            if ram_value is not None and ram_value < criteria["min_ram_gb"]:
                continue

        # Storage filter
        if criteria.get("min_storage_gb") is not None:
            storage_value = _extract_gb(combined_text, r"storage|ssd|hdd|rom")
            if storage_value is not None and storage_value < criteria["min_storage_gb"]:
                    continue

        filtered.append(p)

    # Rank by price (lowest first), then by rating (highest first)
    filtered.sort(key=lambda x: (x.get("price") or 9999, -(x.get("rating") or 0)))

    return filtered


def recommend(products: list) -> dict:
    """Returns the top recommended product."""
    if not products:
        return None
    return products[0]  # after sorting, best value is first``