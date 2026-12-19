# Scripts Guide

## Overview

This project includes several utility scripts for seeding demo data and extracting analysis. All scripts are located in `backend/scripts/`.

---

## Setup & Seeding Scripts

### `seed_demo_accounts.py`
**Purpose:** Creates demo user accounts in Firebase Auth and Firestore.

**Usage:**
```bash
cd backend
python scripts/seed_demo_accounts.py
```

**What it does:**
- Creates 4 demo accounts (farmer, insurer, auditor, admin)
- Sets predefined passwords for easy testing
- Creates user documents in Firestore with correct roles
- If accounts already exist, updates their passwords and roles

**Output:**
```
[created]  admin@paratrust.dev  (uid=xyz...)
           Firestore role=admin  ✓
...

Done. Credentials:
--------------------------------------------
  admin       admin@paratrust.dev  /  Admin@1234
  auditor     auditor@paratrust.dev  /  Auditor@1234
  insurer     insurer@paratrust.dev  /  Insurer@1234
  farmer      farmer@paratrust.dev  /  Farmer@1234
--------------------------------------------
```

**When to use:**
- After fresh Firebase setup
- When demo accounts need password reset
- Before demonstrations

---

### `seed_100_farms.py`
**Purpose:** Generates 100 demo farms with realistic data distributed across the demo district.

**Usage:**
```bash
cd backend
python scripts/seed_100_farms.py
```

**What it does:**
- Creates 100 farmers with profiles in Firestore
- Generates farm boundaries within the demo district
- Assigns crops, areas, and seasons
- Creates corresponding farmer_profiles and farms collections
- Links farms to farmers

**When to use:**
- Setting up a demo environment
- Testing map performance with many farms
- Showcasing system at scale

**Note:** Requires Firebase credentials to be configured.

---

### `seed_geo.py`
**Purpose:** Seeds district boundaries and geographic features (rivers, water bodies, demo district outline).

**Usage:**
```bash
cd backend
python scripts/seed_geo.py
```

**What it does:**
- Loads district boundary GeoJSON
- Creates district document in Firestore
- Seeds water bodies and rivers
- Sets up geographic reference data

**When to use:**
- First-time setup
- After resetting Firestore data
- When updating district boundaries

---

## Analysis & Extraction Scripts

### `extract_imd_event.py`
**Purpose:** Extracts real IMD (India Meteorological Department) rainfall data for specific events.

**Usage:**
```bash
cd backend
python scripts/extract_imd_event.py
```

**What it does:**
- Fetches IMD district rainfall data
- Extracts specific weather events
- Formats for replay analysis

**When to use:**
- Building real-data replay scenarios
- Validating engine against historical events

---

### `extract_validation_event.py`
**Purpose:** Extracts RWBCIS (Restructured Weather Based Crop Insurance Scheme) validation events.

**Usage:**
```bash
cd backend
python scripts/extract_validation_event.py
```

**What it does:**
- Extracts the official RWBCIS worked example
- Formats for engine validation
- Verifies engine calculations match published results

**When to use:**
- Validating engine implementation
- Testing replay functionality

---

### `fetch_era5_rainfall.py`
**Purpose:** Fetches ERA5 reanalysis rainfall data from Copernicus Climate Data Store.

**Usage:**
```bash
cd backend
python scripts/fetch_era5_rainfall.py
```

**What it does:**
- Downloads ERA5 historical rainfall gridded data
- Processes NetCDF format
- Extracts data for demo district

**Requirements:**
- CDS API credentials in `~/.cdsapirc`
- cdsapi Python package installed

**When to use:**
- Obtaining real historical rainfall data
- Building realistic baseline comparisons

---

### `make_readme_charts.py`
**Purpose:** Generates charts and visualizations for README documentation.

**Usage:**
```bash
cd backend
python scripts/make_readme_charts.py
```

**What it does:**
- Creates payout curve charts
- Generates claim pipeline diagrams
- Exports to `docs/img/`

**When to use:**
- Updating README documentation
- Regenerating charts after engine changes

---

### `portfolio_backtest.py`
**Purpose:** Runs backtest analysis on a portfolio of policies against historical events.

**Usage:**
```bash
cd backend
python scripts/portfolio_backtest.py
```

**What it does:**
- Loads policy portfolio
- Applies historical events
- Calculates what payouts would have been
- Generates performance metrics

**When to use:**
- Testing engine performance
- Validating policy parameters
- Risk analysis

---

## Running Scripts Safely

### Prerequisites
All scripts require:
1. Virtual environment activated: `source venv/bin/activate` (or `.\venv\Scripts\activate` on Windows)
2. Environment variables configured in `backend/.env`
3. Firebase credentials in `backend/firebase-credentials.json`

### Common Issues

**"Firebase not initialized"**
- Ensure `firebase-credentials.json` exists in `backend/`
- Check `.env` has correct `FIREBASE_*` variables

**"Module not found"**
- Run `pip install -r requirements.txt`
- Ensure virtual environment is activated

**"Firestore permission denied"**
- Check Firebase console → Firestore → Rules
- Ensure service account has correct permissions

---

## Script Development Guidelines

When adding new scripts:

1. **Add docstring at top:**
   ```python
   """
   Brief description.
   Usage: python scripts/script_name.py
   """
   ```

2. **Add to this document** with:
   - Purpose
   - Usage command
   - What it does
   - When to use it

3. **Handle errors gracefully:**
   ```python
   try:
       # script logic
   except Exception as e:
       print(f"Error: {e}")
       sys.exit(1)
   ```

4. **Add progress indicators** for long-running operations:
   ```python
   print(f"Processing {i+1}/{total}...")
   ```

5. **Print clear success message:**
   ```python
   print("✓ Script completed successfully")
   ```

---

## Maintenance

### Cleanup Commands

**Remove all __pycache__:**
```bash
find . -type d -name "__pycache__" -exec rm -rf {} +
```

**Remove all .pyc files:**
```bash
find . -type f -name "*.pyc" -delete
```

**Clean virtual environment (then reinstall):**
```bash
rm -rf venv/
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

---

## Quick Reference

| Script | Time | Requires Network | Modifies DB |
|--------|------|------------------|-------------|
| `seed_demo_accounts.py` | <5s | Yes (Firebase) | Yes |
| `seed_100_farms.py` | ~30s | Yes (Firebase) | Yes |
| `seed_geo.py` | <5s | Yes (Firebase) | Yes |
| `extract_imd_event.py` | ~10s | Yes (IMD API) | No |
| `extract_validation_event.py` | <5s | No | No |
| `fetch_era5_rainfall.py` | 2-5min | Yes (CDS) | No |
| `make_readme_charts.py` | <10s | No | No |
| `portfolio_backtest.py` | 10-30s | Yes (Firebase) | No |

---

## Support

For script issues:
1. Check this documentation
2. Review script docstring
3. Check `backend/.env` configuration
4. Verify Firebase credentials
5. See main README.md troubleshooting section
