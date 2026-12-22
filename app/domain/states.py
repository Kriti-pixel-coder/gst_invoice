"""GST state and union territory codes (the first two digits of a GSTIN).

Check this table against the official list on the GST portal (gst.gov.in)
before relying on it for real data. Codes 25 and 28 were used for areas that
have since been merged or split, so they are deliberately not listed.
"""

STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh(New)",
    "38": "Ladakh",
}

# Union territories without a legislature charge UTGST instead of SGST.
UT_WITHOUT_LEGISLATURE = frozenset({"04", "26", "31", "35", "38"})


def is_valid_state_code(code: str) -> bool:
    return code in STATES


def state_name(code: str) -> str | None:
    return STATES.get(code)


def state_code_from_text(text: str | None) -> str | None:
    """'West Bengal (19)' / '19' / 'West Bengal' -> '19'. None if no state is found.

    Invoices print place of supply in different ways; the rules need the 2-digit code.
    """
    import re
    if not text:
        return None
    text = str(text).strip()
    m = re.search(r"\((\d{2})\)", text) or re.fullmatch(r"(\d{2})", text)
    if m:
        return m.group(1) if is_valid_state_code(m.group(1)) else None
    low = " ".join(text.lower().replace("-", " ").split())
    for code, name in STATES.items():
        if name.lower().replace("-", " ") in low:
            return code
    return None
