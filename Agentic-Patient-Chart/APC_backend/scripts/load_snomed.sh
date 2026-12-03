#!/usr/bin/env bash
# Load the SNOMED CT US Edition into Snowstorm Lite, then point APC at it.
#
# 1. Create a free UMLS account at https://uts.nlm.nih.gov and accept the UMLS
#    license (it includes the SNOMED CT Affiliate License; no fee in the US).
# 2. Download the SNOMED CT US Edition RF2 zip (SnomedCT_ManagedServiceUS_*.zip).
# 3. docker compose --profile terminology up -d
# 4. Run this script with the zip path and the release version URI.
#
# The upload endpoint below follows the Snowstorm Lite README; check it for your version.
set -euo pipefail
ZIP="${1:?usage: load_snomed.sh <SnomedCT_US_RF2.zip> <version-uri e.g. http://snomed.info/sct/731000124108/version/20260301>}"
VERSION_URI="${2:?version URI required}"
HOST="${SNOWSTORM_HOST:-http://localhost:8085}"
curl -u "admin:${SNOWSTORM_ADMIN_PASSWORD:-change-me}" \
  --form "file=@${ZIP}" \
  --form "version-uri=${VERSION_URI}" \
  "${HOST}/fhir-admin/load-package"
echo
echo "Loaded. Now set SNOWSTORM_URL=${HOST}/fhir in .env and restart the API."
