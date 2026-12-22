# GST Invoice Inbox (v1.0.0)

GST Invoice Inbox reads Indian GST purchase invoices (text PDFs, scanned PDFs, and phone photos), extracts structured fields, automatically flags and corrects line-item calculation errors for review, validates GST rules, and exports approved invoices to CSV, a monthly purchase register, and Tally XML.

Starts clean as a brand-new application with no preloaded sample data.

---

## 1. Install

### Option A: Local Python Virtual Environment (Recommended)

**Prerequisites**
- Python **3.11 – 3.13**
- **Tesseract OCR** (required for scanned PDFs and JPG/PNG photos):
  - **Windows**: Install from UB Mannheim Tesseract OCR (`C:\Program Files\Tesseract-OCR\tesseract.exe`).
  - **Ubuntu / Debian**: `sudo apt-get update && sudo apt-get install -y tesseract-ocr tesseract-ocr-eng`
  - **macOS**: `brew install tesseract`

**Install steps (Windows PowerShell)**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

**Install steps (Linux / macOS)**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### Option B: Docker Compose (Includes Tesseract OCR)

**Prerequisites**: Docker Engine + Docker Compose v2.

```bash
cp .env.example .env
# Edit .env with your GROQ_API_KEY and GROQ_MODEL (see Configure below)
docker compose up --build
```
The app will be available at **http://localhost:8501**.

---

## 2. Configure

Copy `.env.example` to `.env` and fill in your settings:

```powershell
copy .env.example .env    # Windows
# cp .env.example .env    # Linux/macOS
```

Key environment variables:

| Variable | Required | Default | Description |
|---|---|---|---|
| `GROQ_API_KEY` | Yes (for upload) | — | Primary Groq API key |
| `GROQ_MODEL` | Yes (for upload) | — | Primary Groq model (e.g. `openai/gpt-oss-120b`) |
| `FALL_BACK_GROQ_API_KEY` | No | — | Fallback Groq API key if primary fails/rate-limits |
| `FALL_BACK_GROQ_MODEL` | No | — | Fallback Groq model (e.g. `openai/gpt-oss-20b`) |
| `DATABASE_URL` | No | `sqlite:///data/inbox.db` | SQLAlchemy database URL |
| `UPLOAD_DIR` | No | `data/uploads` | Folder where uploaded invoice files are stored |
| `TESSERACT_CMD` | On Windows | `tesseract` | Path to `tesseract.exe` if not on `PATH` |
| `MAX_UPLOAD_MB` | No | `10` | Max upload size in MB |
| `MAX_PDF_PAGES` | No | `20` | Max pages allowed per PDF |
| `MAX_IMAGE_DIM` | No | `10000` | Max width or height (pixels) for JPG/PNG uploads |
| `MAX_IMAGE_PIXELS` | No | `25000000` | Max total pixels per image upload |
| `LOG_LEVEL` | No | `INFO` | Structured JSON log level (`INFO`, `WARNING`, `ERROR`) |

> **Never commit `.env` or API keys to source control.**

---

## 3. Use

### Start the App
```powershell
# Ensure your virtual environment is active
python -m tools.bootstrap
streamlit run app/inbox_app.py
```
Open **http://localhost:8501** in your browser.

### First-Time Setup & Roles
1. **Create Admin**: On first launch, the app prompts you to create the initial **administrator** account (password minimum 10 characters; stored as a salted Argon2id hash).
2. **Add Clients & Staff** (Admin only): Open the **Admin** page in the sidebar to:
   - Add clients (`Client name` + 15-character `GSTIN`).
   - Create `staff` (or additional `admin`) accounts and enable/disable accounts.
   - Assign specific clients to each staff member.
3. **Per-Client Isolation**:
   - **Admins** see all clients in the sidebar and have access to the **Admin** console and full append-only **Audit log**.
   - **Staff** see and can access **only** the clients assigned to them; unassigned clients are hidden in the UI and blocked on the server.

### Daily Workflow
- **Dashboard**: View document status counts (`Needs review`, `Approved`, `Rejected`, `Failed`), top validation findings, recent activity, and live system health checks (Database, Groq, Tesseract, Upload folder).
- **Invoices by Client**: View all authorized invoices in one place sorted alphabetically by client, and click **Open** on any invoice to render its pages/image, extracted fields, line items, and audit history inline inside the app without downloading (admins see all clients; staff see only assigned clients).
- **Upload**: Select a client and financial year, then upload `.pdf`, `.jpg`, or `.png` invoices.
  - Text PDFs are read directly; scans/photos go through Tesseract OCR + GSTIN checksum repair.
  - Line-item arithmetic mismatches are automatically noted and corrected, and any corrected invoice is routed to **Review** (`CALCULATION_CORRECTED`).
- **Review**: Inspect the original file side-by-side with extracted fields and line items.
  - Red items are blocking GST errors that must be corrected (or confirmed with **Yes, this is correct (remove error)** after human verification against the original invoice) before approval.
  - Orange items are warnings (including auto-corrected calculations or OCR-repaired GSTINs) that can be verified and accepted.
  - Every field edit, error confirmation, warning acceptance, approval, and rejection is recorded in the append-only audit log.
- **Exports**: Download CSV (by invoice or line item), Monthly Purchase Register CSV, or Tally Purchase Vouchers XML (validated against `tally_voucher.xsd`).

### Developer / Verification Commands
```powershell
# Run automated test suite
python -m pytest -q

# Build versioned release archive in dist/
python -m tools.build_release
```

---

## 4. Troubleshoot

| Symptom | Cause | Fix |
|---|---|---|
| **AI service (Groq) is missing in Dashboard / Upload** | `GROQ_API_KEY` or `GROQ_MODEL` is unset or still placeholder | Set valid values in `.env` and restart Streamlit. |
| **OCR (Tesseract) not found** | Tesseract is not installed or `TESSERACT_CMD` is wrong | Install Tesseract OCR and set `TESSERACT_CMD` in `.env` (or add to `PATH`). |
| **`Too many wrong attempts. Try again in 60 seconds.`** | Account locked after 5 wrong passwords | Wait 60 seconds; lockout clears automatically on the server. |
| **`No clients are assigned to your account yet.`** | Staff user has no rows in `assignments` | Sign in as an admin -> **Admin** -> **Staff & assignments** -> assign a client. |
| **Rate limit (`429`) from Groq** | Primary model/key quota reached | Configure `FALL_BACK_GROQ_API_KEY` and `FALL_BACK_GROQ_MODEL` in `.env`. |
| **`database is locked` on SQLite** | Another process holds an old non-WAL lock | Restart running processes so SQLite initializes in WAL mode with 30s timeout. |
| **Encrypted or oversized PDF/image rejected** | Security & resource limits triggered | Decrypt PDF or stay within `MAX_UPLOAD_MB` / `MAX_PDF_PAGES` / `MAX_IMAGE_DIM`. |

---

## 5. Uninstall

1. Stop the running Streamlit or Docker Compose process (`Ctrl+C` or `docker compose down`).
2. **Back up** any needed exports or database files (`data/inbox.db` and `data/uploads/`).
3. Delete the virtual environment and project folder (and Docker images if used):
   ```powershell
   # Optional: remove Docker containers & image
   docker compose down --rmi local

   # Remove local project directory (run from parent folder)
   Remove-Item -Recurse -Force gst_inbox
   ```
