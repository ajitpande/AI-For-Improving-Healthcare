"""A small, built-in SNOMED CT subset so the project runs offline.

Real use: load the licensed SNOMED CT US Edition (free in the US under the UMLS
license) into Snowstorm Lite and set SNOWSTORM_URL. Then every lookup and
subsumption test below goes to the real terminology server instead.

The concepts here are a hand-picked demo slice. Verify every code against the
licensed release before relying on it.
"""
from __future__ import annotations

SNOMED = "http://snomed.info/sct"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"

# concept_id -> (preferred term, semantic tag, [parent concept ids])
CONCEPTS: dict[str, tuple[str, str, list[str]]] = {
    # upper hierarchy (simplified)
    "404684003": ("Clinical finding", "finding", []),
    "64572001": ("Disease", "disorder", ["404684003"]),
    "362969004": ("Disorder of endocrine system", "disorder", ["64572001"]),
    "49601007": ("Disorder of cardiovascular system", "disorder", ["64572001"]),
    "50043002": ("Disorder of respiratory system", "disorder", ["64572001"]),
    "90708001": ("Kidney disease", "disorder", ["64572001"]),
    "420134006": ("Propensity to adverse reactions", "finding", ["404684003"]),
    "609328004": ("Allergic disposition", "finding", ["420134006"]),
    # endocrine / metabolic
    "73211009": ("Diabetes mellitus", "disorder", ["362969004"]),
    "44054006": ("Diabetes mellitus type 2", "disorder", ["73211009"]),
    "46635009": ("Diabetes mellitus type 1", "disorder", ["73211009"]),
    "55822004": ("Hyperlipidemia", "disorder", ["362969004"]),
    # cardiovascular
    "38341003": ("Hypertensive disorder", "disorder", ["49601007"]),
    "59621000": ("Essential hypertension", "disorder", ["38341003"]),
    "49436004": ("Atrial fibrillation", "disorder", ["49601007"]),
    "84114007": ("Heart failure", "disorder", ["49601007"]),
    # respiratory
    "195967001": ("Asthma", "disorder", ["50043002"]),
    "13645005": ("Chronic obstructive lung disease", "disorder", ["50043002"]),
    # renal
    "709044004": ("Chronic kidney disease", "disorder", ["90708001"]),
    # allergies (findings)
    "91936005": ("Allergy to penicillin", "finding", ["609328004"]),
    "91939003": ("Allergy to sulfonamide", "finding", ["609328004"]),
}

# Simple one-to-one maps for the demo (real maps come from the SNOMED CT to ICD-10-CM map).
ICD10_MAP: dict[str, tuple[str, str]] = {
    "44054006": ("E11.9", "Type 2 diabetes mellitus without complications"),
    "46635009": ("E10.9", "Type 1 diabetes mellitus without complications"),
    "73211009": ("E11.9", "Type 2 diabetes mellitus without complications"),
    "59621000": ("I10", "Essential (primary) hypertension"),
    "38341003": ("I10", "Essential (primary) hypertension"),
    "55822004": ("E78.5", "Hyperlipidemia, unspecified"),
    "195967001": ("J45.909", "Unspecified asthma, uncomplicated"),
    "13645005": ("J44.9", "Chronic obstructive pulmonary disease, unspecified"),
    "709044004": ("N18.9", "Chronic kidney disease, unspecified"),
    "49436004": ("I48.91", "Unspecified atrial fibrillation"),
    "84114007": ("I50.9", "Heart failure, unspecified"),
}

# Value sets defined by SNOMED subsumption (descendants-or-self), used by the measures.
VALUE_SETS = {
    "diabetes": "73211009",
    "hypertension": "38341003",
    "asthma": "195967001",
    "ckd": "709044004",
}
