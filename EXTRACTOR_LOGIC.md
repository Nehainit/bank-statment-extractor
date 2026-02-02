# GenericBankStatementExtractor - Logic and Architecture

## 1. Overview

The `GenericBankStatementExtractor` is a semantic bank statement extraction component designed for Indian bank statements. Unlike simple pattern-matching approaches, it uses a combination of:

- **Tesseract OCR** for text extraction
- **Geometric/positional analysis** for column detection
- **Financial consistency validation** to verify transaction accuracy

**Key Characteristics:**
- Target: Indian bank statements (supports various formats)
- Technology: Tesseract OCR (OEM 3, PSM 6) + geometric analysis
- Validation: Balance-based credit/debit classification with financial verification

**Source:** `generic_bank_statement_extractor.py:18-31`

---

## 2. Processing Pipeline

The extraction follows a 9-step pipeline:

```
PDF Input
    │
    ▼
┌─────────────────────────────────┐
│ 1. PDF to Images (DPI=150)      │  Line 823-845
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 2. Parallel OCR Execution       │  Line 133-155
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 3. Document Validation          │  Line 701-817
│    (Pre-flight Check)           │
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 4. Word Grouping into Lines     │  Line 905-915
│    (using line_tolerance)       │
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 5. Header Detection &           │  Line 925-967
│    Column Position Extraction   │
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 6. Opening Balance Extraction   │  Line 633-659
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 7. Transaction Parsing with     │  Line 969-1103
│    Continuation Line Handling   │
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 8. Financial Validation         │  Line 599-626
└─────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────┐
│ 9. Quality Gates                │  Line 1107-1163
└─────────────────────────────────┘
    │
    ▼
CSV/JSON Output
```

### Pipeline Details

#### Step 1: PDF to Images
Converts PDF pages to images at 150 DPI using `pdf2image`. Uses 4 threads for parallel conversion.

```python
pages = convert_from_path(pdf_path, dpi=150, thread_count=4, userpw=pdf_pw)
```

#### Step 2: Parallel OCR
For PDFs with 3+ pages, OCR runs in parallel using `ThreadPoolExecutor` with up to 4 workers:

```python
# Line 133-155
with ThreadPoolExecutor(max_workers=min(4, len(pages))) as executor:
    futures = [executor.submit(self.ocr_single_page, (i, img)) for i, img in enumerate(pages)]
```

#### Step 3-9: Detailed in following sections

---

## 3. Key Algorithms

### 3.1 Monetary Value Detection (`looks_like_money`)

**Location:** `generic_bank_statement_extractor.py:157-227`

Determines if a string represents a monetary value rather than a reference number or ID.

**Two Modes:**

| Mode | When Used | Acceptance Criteria |
|------|-----------|---------------------|
| Basic (`strict=False`) | Word is near known amount columns | Comma OR decimal OR sign OR value >= 1000 |
| Strict (`strict=True`) | Word is NOT near amount columns | REQUIRES comma OR decimal OR sign (+/-) |

**Formatting Indicators:**
- Comma formatting: `1,23,456.78` or `123,456.78`
- Decimal with 2 digits: `.00`, `.50`, `.63`
- Sign prefix: `+343.00`, `-5.00`

**Rejection Rules:**
- Contains alphabetic characters (rejects `NOO124001`)
- In strict mode: plain numbers without formatting (rejects `2025`, `1234`)

```python
# Strict mode requires at least one formatting indicator
if strict:
    if has_comma or has_proper_decimal or has_sign:
        return True
    return False  # Plain numbers rejected in strict mode
```

### 3.1.1 Two-Tier Filtering (`find_monetary_values`)

**Location:** `generic_bank_statement_extractor.py:311-356`

Uses position-based filtering to prevent narration content from being detected as amounts.

**Algorithm:**
1. Calculate `min_amount_x = min(debit_column_x, credit_column_x, balance_column_x) - tolerance`
2. For each word:
   - If `word_x >= min_amount_x` → use basic `looks_like_money`
   - If `word_x < min_amount_x` → use strict `looks_like_money`

**Example for Kotak statement:**
```
Columns detected: debit=814, credit=957, balance=1157
min_amount_x = 814 - 50 = 764

"2025" at x≈300 (narration) → strict mode → REJECTED (no formatting)
"+343.00" at x≈957 (credit) → basic mode → ACCEPTED (has sign)
"47,588.63" at x≈1157 (balance) → basic mode → ACCEPTED (has comma/decimal)
```

### 3.2 Column Position Detection (`extract_column_positions_from_header`)

**Location:** `generic_bank_statement_extractor.py:325-348`

Extracts x-positions of Debit/Credit/Balance columns from header rows. This enables accurate transaction classification when balance-based logic is unavailable (e.g., first transaction).

**Detected Headers:**
- **Debit:** `debit`, `withdrawal`, `withdrawals`, `dr`, `debit(dr)`, `dr.`
- **Credit:** `credit`, `deposit`, `deposits`, `cr`, `credit(cr)`, `cr.`
- **Balance:** `balance`, `bal`, `closing`, `running`

```python
# Line 330-347
for word in header_line:
    word_text = word['text'].lower().strip()
    word_x = word['left']
    if word_text in ['debit', 'withdrawal', 'withdrawals', 'dr', ...]:
        self.debit_column_x = word_x
    elif word_text in ['credit', 'deposit', 'deposits', 'cr', ...]:
        self.credit_column_x = word_x
```

### 3.3 Balance Identification (`identify_balance`)

**Location:** `generic_bank_statement_extractor.py:302-323`

Identifies which monetary value in a transaction line is the balance.

**Primary Method:** Match against known `balance_column_x` position (within 50px tolerance)
```python
# Line 311-316
if abs(amt_x - self.balance_column_x) <= column_tolerance:
    return (amt_value, amt_x)
```

**Fallback:** Rightmost monetary value on the line
```python
# Line 319-321
rightmost = amounts[-1]
return (rightmost[0], rightmost[1])
```

### 3.4 Credit/Debit Classification (`categorize_transaction_amounts`)

**Location:** `generic_bank_statement_extractor.py:376-597`

Uses a multi-tier approach to classify transaction amounts:

**Tier 1 - Balance Change Analysis (Primary):**
```python
# Line 406-442
if self.last_known_balance is not None and result['Balance'] is not None:
    balance_change = result['Balance'] - self.last_known_balance

    # Balance increased → Credit
    if abs(balance_change - txn_amount) < 0.01:
        result['Credit'] = txn_amount
    # Balance decreased → Debit
    elif abs(balance_change + txn_amount) < 0.01:
        result['Debit'] = txn_amount
```

**Tier 2 - Column Position Matching (Fallback):**
```python
# Line 443-478
column_type = self.classify_amount_by_column_position(txn_x)
if column_type == 'Credit':
    result['Credit'] = txn_amount
elif column_type == 'Debit':
    result['Debit'] = txn_amount
```

**Tier 3 - Default to Debit (Last Resort):**
```python
# Line 476-478
result['Debit'] = txn_amount  # Default when no information available
```

### 3.5 Financial Validation (`validate_transaction_financially`)

**Location:** `generic_bank_statement_extractor.py:599-626`

Validates each transaction using the formula:

```
Expected Balance = Old Balance - Debit + Credit
```

**Tolerance:** 0.02 (2 paise) to account for rounding differences

```python
# Line 614-621
expected_balance = self.last_known_balance
if debit:
    expected_balance -= debit
if credit:
    expected_balance += credit

difference = abs(expected_balance - balance)
is_valid = difference < 0.02
```

**Note:** Failed validation does not reject the transaction. Instead, it logs a warning and resets balance tracking to prevent cascading failures (Line 1054-1062).

---

## 4. Skip Logic

**Location:** `generic_bank_statement_extractor.py:86-97`

The `SKIP_LINE_KEYWORDS` list filters out non-transaction lines:

```python
SKIP_LINE_KEYWORDS = [
    # Balance rows
    'opening balance', 'closing balance', 'closing bal', 'cl. bal',

    # Summary rows
    'total', 'subtotal', 'grand total', 'page total',

    # Carried forward rows
    'carried forward', 'brought forward', 'balance b/f', 'balance c/f',

    # Header/metadata rows
    'statement period', 'account number', 'account type', 'currency',
    'account holder', 'branch', 'ifsc', 'micr', 'address',

    # Analysis sections
    'analysis', 'activity between', 'overdraft drawing', 'sweep td'
]
```

The `is_summary_line()` method (Line 628-631) checks each line against these keywords:

```python
def is_summary_line(self, line_text: str) -> bool:
    line_lower = line_text.lower()
    return any(keyword in line_lower for keyword in self.SKIP_LINE_KEYWORDS)
```

---

## 5. Configuration Options

**Location:** `generic_bank_statement_extractor.py:32-67`

| Parameter | Default | Description |
|-----------|---------|-------------|
| `confidence_threshold` | 0 | Minimum OCR confidence score (0-100). Words below this threshold are discarded. |
| `line_tolerance` | 15 | Pixel tolerance for grouping OCR words into lines. Words within this vertical distance are considered same line. |
| `column_tolerance` | 50 | Pixel tolerance for matching amounts to column positions (internal, Line 110). |
| `pdf_password` | "" | Password for encrypted PDF files. |
| `output_format` | "csv" | Output format: `csv` or `json`. |

**Usage in code:**

```python
# Line 892 - confidence_threshold
if int(data['conf'][i]) > self.confidence_threshold:

# Line 910 - line_tolerance
if abs(word['top'] - last_word['top']) < self.line_tolerance:

# Line 312 - column_tolerance
if abs(amt_x - self.balance_column_x) <= column_tolerance:
```

---

## 6. Quality Gates

The extractor implements a two-phase validation system:

### Phase 1: Pre-flight Validation

**Location:** `generic_bank_statement_extractor.py:701-817`

Validates document is a bank statement BEFORE extraction:

| Check | Threshold | Purpose |
|-------|-----------|---------|
| Date count | >= 3 | Ensure transaction dates present |
| Amount count | >= 5 | Ensure monetary values present |
| Financial keywords | >= 2 | Detect banking terminology |
| Date/amount ratio | 0.5 - 10 | Validate reasonable transaction structure |

**Quick validation** (Line 701-734) is used for PDFs <= 3 pages to save time.

### Phase 2: Post-extraction Validation

**Location:** `generic_bank_statement_extractor.py:1107-1163`

Validates extraction quality AFTER processing:

| Gate | Threshold | Failure Message |
|------|-----------|-----------------|
| Transactions with amounts | >= 80% | "Only X/Y have amounts" |
| Transactions with narration | >= 50% | "Only X/Y have narration" |
| Minimum transactions | >= 3 | "Too few transactions (X, need >=3)" |

```python
# Line 1137-1152
# Gate 1: At least 80% should have amounts
if transactions_with_amounts / total_transactions < 0.8:
    quality_failures.append(...)

# Gate 2: At least 50% should have narration
if transactions_with_narration / total_transactions < 0.5:
    quality_failures.append(...)

# Gate 3: Should have at least 3 transactions
if total_transactions < 3:
    quality_failures.append(...)
```

**On failure:** Returns `None` instead of partial/low-quality data.

---

## 7. Continuation Line Handling

**Location:** `generic_bank_statement_extractor.py:996-1025`

Transactions often span multiple lines (narration continuation). The extractor handles this by:

1. Detecting lines without dates following a transaction
2. Checking vertical distance (< 120px from main line)
3. Merging text content while avoiding summary lines

```python
# Line 1014-1023
next_line_y = next_line[0]['top']
if abs(next_line_y - main_line_y) > 120:
    break  # Too far, new transaction

has_text = any(
    not self.looks_like_money(w['text']) and not w['text'].isdigit()
    for w in next_line
)
if has_text:
    transaction_lines.append(next_line)
```

---

## 8. Date Parsing

**Location:** `generic_bank_statement_extractor.py:74-83, 236-263`

Supported date patterns:

| Pattern | Example |
|---------|---------|
| `DD/MM/YYYY` | 01/12/2024 |
| `DD-MM-YYYY` | 01-12-2024 |
| `DD MMM YYYY` | 01 Dec 2024 |
| `DD MMMM YYYY` | 01 December 2024 |
| `DD.MM.YYYY` | 01.12.2024 |
| `DD MMM, YYYY` | 01 Dec, 2024 |

All dates are normalized to `DD/MM/YYYY` format and validated against reasonable range (10 years past to 1 day future).

---

## 9. Output Format

The extractor produces a DataFrame/CSV/JSON with columns:

| Column | Description |
|--------|-------------|
| `Date` | Transaction date (DD/MM/YYYY) |
| `Narration` | Transaction description |
| `Debit` | Withdrawal amount (empty if credit) |
| `Credit` | Deposit amount (empty if debit) |
| `Balance` | Running balance after transaction |

Duplicates are removed based on `(Date, Narration, Debit, Credit)` combination (Line 1168-1174).

---

## 10. Error Handling

The extractor distinguishes between:

1. **Validation failures** (returns `None`): Document not a bank statement or quality too low
2. **Processing errors** (raises exception): PDF password issues, conversion failures
3. **Financial mismatches** (logs warning): Balance tracking reset, extraction continues

Password-protected PDF detection (Line 842-844):
```python
if 'password' in error_msg or 'encrypted' in error_msg:
    raise ValueError("PDF is password-protected. Please provide the correct password...")
```
