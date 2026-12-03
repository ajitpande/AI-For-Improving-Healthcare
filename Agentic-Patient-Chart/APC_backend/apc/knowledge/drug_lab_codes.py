"""RxNorm and LOINC reference data for the demo.

RxNorm normalized names and RXCUIs are public domain (NLM). The full RxNorm
release needs a free UMLS license. LOINC is free under the LOINC license.
Verify codes against the official releases before real use.
"""
from __future__ import annotations

RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
LOINC = "http://loinc.org"

# Ingredient RXCUI -> (name, drug class, high_risk)
RX_INGREDIENTS: dict[str, tuple[str, str, bool]] = {
    "6809": ("metformin", "antidiabetic", False),
    "274783": ("insulin glargine", "antidiabetic", True),
    "29046": ("lisinopril", "ace_inhibitor", False),
    "52175": ("losartan", "arb", False),
    "17767": ("amlodipine", "calcium_channel_blocker", False),
    "83367": ("atorvastatin", "statin", False),
    "36567": ("simvastatin", "statin", False),
    "11289": ("warfarin", "anticoagulant", True),
    "1364430": ("apixaban", "anticoagulant", True),
    "1191": ("aspirin", "antiplatelet", False),
    "435": ("albuterol", "bronchodilator", False),
}

DRUG_CLASSES_IMPLYING = {
    # drug class -> SNOMED value-set key it is commonly used for (evidence only, never a diagnosis)
    "antidiabetic": "diabetes",
}

# LOINC code -> (display, unit, abnormal_low, abnormal_high, critical_low, critical_high)
LABS: dict[str, tuple[str, str, float | None, float | None, float | None, float | None]] = {
    "4548-4": ("Hemoglobin A1c", "%", None, 6.4, None, None),
    "13457-7": ("LDL cholesterol (calculated)", "mg/dL", None, 129, None, None),
    "33914-3": ("eGFR", "mL/min/1.73m2", 60, None, 15, None),
    "2160-0": ("Creatinine", "mg/dL", 0.6, 1.3, None, 4.0),
    "2823-3": ("Potassium", "mmol/L", 3.5, 5.1, 2.8, 6.2),
    "6301-6": ("INR", "{INR}", None, 3.0, None, 5.0),
}

VITALS: dict[str, tuple[str, str]] = {
    "8480-6": ("Systolic blood pressure", "mm[Hg]"),
    "8462-4": ("Diastolic blood pressure", "mm[Hg]"),
    "8867-4": ("Heart rate", "/min"),
    "85354-9": ("Blood pressure panel", ""),
}


def ingredient(rxcui: str) -> tuple[str, str, bool] | None:
    return RX_INGREDIENTS.get(rxcui)
