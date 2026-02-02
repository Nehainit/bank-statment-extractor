"""
Standalone Bank Statement Extractor using Tesseract OCR.
Extracted and simplified from the Langflow GenericBankStatementExtractor component.
"""

import pandas as pd
import pytesseract
from pdf2image import convert_from_path
import re
from typing import Optional, Dict, List, Tuple
from dateutil import parser as date_parser
from datetime import datetime, timedelta


class BankStatementExtractor:
    """
    Semantic Bank Statement Extractor with Financial Consistency Validation.
    Uses geometry, context, and balance validation for accurate extraction.
    """

    DATE_PATTERNS = [
        r'\b\d{2}/\d{2}/\d{4}\b',
        r'\b\d{2}-\d{2}-\d{4}\b',
        r'\b\d{2}\s\w{3}\s\d{4}\b',
        r'\b\d{2}\s\w{3,9}\s\d{4}\b',
        r'\b\d{2}\.\d{2}\.\d{4}\b',
    ]

    SKIP_LINE_KEYWORDS = [
        'opening balance', 'closing balance', 'total', 'subtotal',
        'carried forward', 'brought forward', 'summary', 'grand total',
        'page total', 'continued', 'balance b/f', 'balance c/f',
        'statement period', 'account number', 'account type', 'currency',
        'transaction activity', 'statement of account', 'account holder',
        'bank', 'branch', 'ifsc', 'micr', 'address', 'helpline',
        'regd', 'registered', 'office', 'name:', 'date:', 'type:', 'number:',
        'holder details', 'holder:', 'period:'
    ]

    def __init__(self, confidence_threshold: int = 0, line_tolerance: int = 15):
        self.confidence_threshold = confidence_threshold
        self.line_tolerance = line_tolerance
        self.column_tolerance = 50
        self.last_known_balance = None
        self.debit_column_x = None
        self.credit_column_x = None
        self.balance_column_x = None
        self.status_log = []

    def log(self, message: str):
        self.status_log.append(message)

    def looks_like_money(self, s: str) -> bool:
        if not s or s.strip() == '':
            return False
        cleaned = s.replace('₹', '').replace('Rs', '').replace('INR', '').replace(' ', '')
        cleaned = cleaned.replace('(', '').replace(')', '')
        if any(c.isalpha() for c in cleaned):
            return False
        has_comma = ',' in cleaned
        decimal_parts = cleaned.replace(',', '').split('.')
        has_proper_decimal = len(decimal_parts) == 2 and len(decimal_parts[1]) == 2
        try:
            num_str = cleaned.replace(',', '')
            value = float(num_str)
            if value < 1000 and not has_comma and not has_proper_decimal:
                return False
            if has_comma or has_proper_decimal or value >= 1000:
                return True
            return False
        except:
            return False

    def normalize_amount(self, amount_str: str) -> Optional[float]:
        if not amount_str:
            return None
        amount_str = re.sub(r'(₹|Rs\.?|INR|Cr|Dr|CR|DR)\s*', '', amount_str, flags=re.IGNORECASE)
        amount_str = amount_str.replace(' ', '')
        is_negative = False
        if '(' in amount_str and ')' in amount_str:
            is_negative = True
            amount_str = amount_str.replace('(', '').replace(')', '')
        if amount_str.startswith('-'):
            is_negative = True
            amount_str = amount_str[1:]
        try:
            value = float(amount_str.replace(',', ''))
            return -value if is_negative else value
        except:
            return None

    def format_amount(self, value: Optional[float]) -> str:
        if value is None:
            return ""
        return f"{abs(value):.2f}"

    def parse_date(self, date_str: str) -> Optional[str]:
        if not date_str or date_str.strip() == '':
            return None
        try:
            parsed = date_parser.parse(date_str, dayfirst=True)
            if parsed.year < 1900 or parsed.year > 2100:
                return None
            return parsed.strftime('%d/%m/%Y')
        except:
            for pattern in self.DATE_PATTERNS:
                match = re.search(pattern, date_str)
                if match:
                    return match.group()
            return None

    def is_valid_transaction_date(self, date_str: str) -> bool:
        try:
            parsed = date_parser.parse(date_str, dayfirst=True)
            now = datetime.now()
            min_date = now - timedelta(days=10*365)
            max_date = now + timedelta(days=1)
            return min_date <= parsed <= max_date
        except:
            return True

    def find_date_in_line(self, line_words: List[Dict]) -> Optional[Tuple[str, int]]:
        if not line_words:
            return None
        for word in line_words:
            for pattern in self.DATE_PATTERNS:
                if re.search(pattern, word['text']):
                    return word['text'], word['left']
        line_text = " ".join([w['text'] for w in line_words])
        for pattern in self.DATE_PATTERNS:
            match = re.search(pattern, line_text)
            if match:
                date_text = match.group()
                for word in line_words:
                    if any(part in word['text'] for part in date_text.split('/')):
                        return date_text, word['left']
        return None

    def find_monetary_values(self, line_words: List[Dict]) -> List[Tuple[float, int, str]]:
        candidates = []
        for word in line_words:
            if self.looks_like_money(word['text']):
                normalized = self.normalize_amount(word['text'])
                if normalized is not None and normalized > 0:
                    candidates.append((normalized, word['left'], word['text']))
        candidates.sort(key=lambda x: x[1])
        return candidates

    def identify_balance(self, amounts: List[Tuple[float, int, str]]) -> Optional[Tuple[float, int]]:
        if not amounts:
            return None
        rightmost = amounts[-1]
        return (rightmost[0], rightmost[1])

    def extract_column_positions_from_header(self, header_line: List[Dict]) -> None:
        for word in header_line:
            word_text = word['text'].lower().strip()
            word_x = word['left']
            if word_text in ['debit', 'withdrawal', 'withdrawals', 'dr', 'debit(dr)', 'dr.']:
                self.debit_column_x = word_x
            elif word_text in ['credit', 'deposit', 'deposits', 'cr', 'credit(cr)', 'cr.']:
                self.credit_column_x = word_x
            elif word_text in ['balance', 'bal', 'closing', 'running']:
                self.balance_column_x = word_x

    def classify_amount_by_column_position(self, amount_x: int) -> Optional[str]:
        if self.debit_column_x is None and self.credit_column_x is None:
            return None
        debit_dist = abs(amount_x - self.debit_column_x) if self.debit_column_x else float('inf')
        credit_dist = abs(amount_x - self.credit_column_x) if self.credit_column_x else float('inf')
        if debit_dist < self.column_tolerance and debit_dist < credit_dist:
            return 'Debit'
        elif credit_dist < self.column_tolerance and credit_dist < debit_dist:
            return 'Credit'
        if self.debit_column_x is not None and self.credit_column_x is not None:
            if debit_dist < credit_dist:
                return 'Debit'
            else:
                return 'Credit'
        return None

    def categorize_transaction_amounts(
        self,
        amounts: List[Tuple[float, int, str]],
        balance_info: Optional[Tuple[float, int]]
    ) -> Dict[str, Optional[float]]:
        result = {'Debit': None, 'Credit': None, 'Balance': None}
        if not amounts:
            return result

        if balance_info:
            balance_value, balance_x = balance_info
            result['Balance'] = balance_value
            remaining_amounts = [amt for amt in amounts if abs(amt[1] - balance_x) > 10]
        else:
            remaining_amounts = amounts

        if len(remaining_amounts) == 1:
            txn_amount = remaining_amounts[0][0]
            txn_x = remaining_amounts[0][1]

            if self.last_known_balance is not None and result['Balance'] is not None:
                balance_change = result['Balance'] - self.last_known_balance
                if abs(balance_change - txn_amount) < 0.01:
                    result['Credit'] = txn_amount
                elif abs(balance_change + txn_amount) < 0.01:
                    result['Debit'] = txn_amount
                else:
                    if balance_change > 0:
                        result['Credit'] = txn_amount
                    elif balance_change < 0:
                        result['Debit'] = txn_amount
                    else:
                        column_type = self.classify_amount_by_column_position(txn_x)
                        if column_type == 'Credit':
                            result['Credit'] = txn_amount
                        else:
                            result['Debit'] = txn_amount
            else:
                column_type = self.classify_amount_by_column_position(txn_x)
                if column_type == 'Credit':
                    result['Credit'] = txn_amount
                elif column_type == 'Debit':
                    result['Debit'] = txn_amount
                else:
                    result['Debit'] = txn_amount

        elif len(remaining_amounts) == 2:
            first_amt = remaining_amounts[0][0]
            first_x = remaining_amounts[0][1]
            second_amt = remaining_amounts[1][0]
            second_x = remaining_amounts[1][1]

            if self.last_known_balance is not None and result['Balance'] is not None:
                balance_change = result['Balance'] - self.last_known_balance
                first_as_debit = abs(balance_change + first_amt) < 0.01
                first_as_credit = abs(balance_change - first_amt) < 0.01
                second_as_debit = abs(balance_change + second_amt) < 0.01
                second_as_credit = abs(balance_change - second_amt) < 0.01

                if first_as_credit:
                    result['Credit'] = first_amt
                elif first_as_debit:
                    result['Debit'] = first_amt
                if second_as_credit:
                    result['Credit'] = second_amt
                elif second_as_debit:
                    result['Debit'] = second_amt

                if result['Debit'] is None and result['Credit'] is None:
                    if balance_change > 0:
                        if abs(balance_change - first_amt) < abs(balance_change - second_amt):
                            result['Credit'] = first_amt
                        else:
                            result['Credit'] = second_amt
                    else:
                        if abs(balance_change + first_amt) < abs(balance_change + second_amt):
                            result['Debit'] = first_amt
                        else:
                            result['Debit'] = second_amt
            else:
                first_type = self.classify_amount_by_column_position(first_x)
                second_type = self.classify_amount_by_column_position(second_x)
                if first_type == 'Debit' and second_type == 'Credit':
                    result['Debit'] = first_amt
                    result['Credit'] = second_amt
                elif first_type == 'Credit' and second_type == 'Debit':
                    result['Credit'] = first_amt
                    result['Debit'] = second_amt
                else:
                    result['Debit'] = first_amt
                    result['Credit'] = second_amt

        return result

    def is_summary_line(self, line_text: str) -> bool:
        line_lower = line_text.lower()
        return any(keyword in line_lower for keyword in self.SKIP_LINE_KEYWORDS)

    def extract_opening_balance(self, lines: List[List[Dict]]) -> Optional[float]:
        for line in lines:
            line_text = " ".join([w['text'] for w in line]).lower()
            if ('opening balance' in line_text or 'balance b/f' in line_text or
                'brought forward' in line_text or 'op bal' in line_text):
                balance_value = None
                for word in line:
                    if self.looks_like_money(word['text']):
                        val = self.normalize_amount(word['text'])
                        if val is not None:
                            balance_value = val
                if balance_value is not None:
                    return balance_value
        return None

    def extract_narration_from_line(
        self,
        line_words: List[Dict],
        date_x: int,
        amount_x_positions: List[int]
    ) -> str:
        if not line_words:
            return ""
        narration_words = []
        min_amount_x = min(amount_x_positions) if amount_x_positions else 99999

        for word in line_words:
            word_x = word['left']
            word_text = word['text']
            is_date = any(re.search(pattern, word_text) for pattern in self.DATE_PATTERNS)
            if is_date:
                continue
            if self.looks_like_money(word_text):
                continue
            if word_text.isdigit() and int(word_text) < 10000:
                continue
            if word_x > date_x + 30 and word_x < min_amount_x - 20:
                narration_words.append(word_text)

        return " ".join(narration_words).strip()

    def validate_document(self, pages) -> Tuple[bool, str]:
        """Quick validation that document looks like a bank statement."""
        total_dates = 0
        total_amounts = 0
        total_keywords = 0
        financial_keywords = ['debit', 'credit', 'balance', 'transaction', 'account', 'statement']

        sample_pages = pages[:min(3, len(pages))]
        for image in sample_pages:
            data = pytesseract.image_to_data(image, config='--oem 3 --psm 6', output_type=pytesseract.Output.DICT)
            page_text = " ".join([
                data['text'][i] for i in range(len(data['text']))
                if int(data['conf'][i]) > 30 and data['text'][i].strip()
            ])
            for pattern in self.DATE_PATTERNS:
                total_dates += len(re.findall(pattern, page_text))
            for word in page_text.split():
                if self.looks_like_money(word):
                    total_amounts += 1
            for kw in financial_keywords:
                if kw in page_text.lower():
                    total_keywords += 1

        if total_dates < 3:
            return False, f"Too few dates found ({total_dates})"
        if total_amounts < 5:
            return False, f"Too few amounts found ({total_amounts})"
        if total_keywords < 2:
            return False, f"Missing financial keywords"
        return True, "Valid"

    def extract(self, pdf_path: str, progress_callback=None) -> Tuple[Optional[pd.DataFrame], str]:
        """
        Extract transactions from PDF.
        Returns (DataFrame, status_message) or (None, error_message).
        """
        self.status_log = []
        self.last_known_balance = None
        self.debit_column_x = None
        self.credit_column_x = None
        self.balance_column_x = None

        try:
            self.log("Converting PDF to images...")
            if progress_callback:
                progress_callback(0.1, "Converting PDF to images...")
            pages = convert_from_path(pdf_path, dpi=200, thread_count=4)
            self.log(f"Converted {len(pages)} pages")
        except Exception as e:
            return None, f"Error converting PDF: {e}"

        # Validate document
        if progress_callback:
            progress_callback(0.2, "Validating document...")
        is_valid, msg = self.validate_document(pages)
        if not is_valid:
            return None, f"Document validation failed: {msg}"
        self.log("Document validation passed")

        all_rows = []
        total_pages = len(pages)

        for page_num, image in enumerate(pages):
            if progress_callback:
                progress = 0.2 + (0.7 * (page_num / total_pages))
                progress_callback(progress, f"Processing page {page_num + 1}/{total_pages}...")

            self.log(f"Processing page {page_num + 1}...")
            data = pytesseract.image_to_data(image, config='--oem 3 --psm 6', output_type=pytesseract.Output.DICT)

            words = []
            for i in range(len(data['text'])):
                if int(data['conf'][i]) > self.confidence_threshold:
                    word = data['text'][i].strip()
                    if word:
                        words.append({
                            'text': word,
                            'left': data['left'][i],
                            'top': data['top'][i],
                            'width': data['width'][i],
                            'height': data['height'][i]
                        })

            words.sort(key=lambda w: (w['top'], w['left']))

            # Group into lines
            lines = []
            if words:
                current_line = [words[0]]
                for word in words[1:]:
                    if abs(word['top'] - current_line[-1]['top']) < self.line_tolerance:
                        current_line.append(word)
                    else:
                        lines.append(current_line)
                        current_line = [word]
                lines.append(current_line)

            # Extract opening balance
            if self.last_known_balance is None:
                opening_balance = self.extract_opening_balance(lines)
                if opening_balance is not None:
                    self.last_known_balance = opening_balance
                    self.log(f"Found opening balance: {opening_balance:.2f}")

            # Find header and column positions
            table_start_idx = 0
            for idx, line in enumerate(lines):
                line_text = " ".join([w['text'] for w in line]).lower()
                has_date_header = any(h in line_text for h in ['date', 'txn date', 'transaction date'])
                has_amount_header = any(h in line_text for h in ['debit', 'credit', 'balance'])

                if has_date_header and has_amount_header:
                    if self.debit_column_x is None:
                        self.extract_column_positions_from_header(line)
                    table_start_idx = idx + 1
                    break

            if table_start_idx == 0:
                for idx, line in enumerate(lines):
                    line_text = " ".join([w['text'] for w in line]).lower()
                    if 'debit' in line_text and 'credit' in line_text:
                        if self.debit_column_x is None:
                            self.extract_column_positions_from_header(line)
                        table_start_idx = idx + 1
                        break

            # Process transactions
            i = table_start_idx
            while i < len(lines):
                line = lines[i]
                if not line:
                    i += 1
                    continue

                line_text = " ".join([w['text'] for w in line])
                if self.is_summary_line(line_text):
                    i += 1
                    continue

                date_info = self.find_date_in_line(line)
                if not date_info:
                    i += 1
                    continue

                date_text, date_x = date_info
                parsed_date = self.parse_date(date_text)
                if not parsed_date or not self.is_valid_transaction_date(parsed_date):
                    i += 1
                    continue

                # Collect continuation lines
                transaction_lines = [line]
                j = i + 1
                main_line_y = line[0]['top']

                while j < len(lines):
                    next_line = lines[j]
                    if not next_line:
                        j += 1
                        continue
                    if self.find_date_in_line(next_line):
                        break
                    next_line_text = " ".join([w['text'] for w in next_line])
                    if self.is_summary_line(next_line_text):
                        break
                    if abs(next_line[0]['top'] - main_line_y) > 120:
                        break
                    has_text = any(not self.looks_like_money(w['text']) and not w['text'].isdigit() for w in next_line)
                    if has_text:
                        transaction_lines.append(next_line)
                    j += 1

                all_transaction_words = []
                for txn_line in transaction_lines:
                    all_transaction_words.extend(txn_line)

                monetary_values = self.find_monetary_values(all_transaction_words)
                if not monetary_values:
                    i = j
                    continue

                amount_x_positions = [x for _, x, _ in monetary_values]
                balance_info = self.identify_balance(monetary_values)
                amount_data = self.categorize_transaction_amounts(monetary_values, balance_info)

                narration = self.extract_narration_from_line(all_transaction_words, date_x, amount_x_positions)

                # Skip suspicious entries
                if len(narration.strip()) < 3 and not (amount_data['Debit'] or amount_data['Credit']):
                    i = j
                    continue

                row_data = {
                    'Date': parsed_date,
                    'Narration': narration,
                    'Debit': self.format_amount(amount_data['Debit']),
                    'Credit': self.format_amount(amount_data['Credit']),
                    'Balance': self.format_amount(amount_data['Balance'])
                }
                all_rows.append(row_data)

                if amount_data['Balance'] is not None:
                    self.last_known_balance = amount_data['Balance']

                i = j

        if progress_callback:
            progress_callback(0.95, "Finalizing...")

        df = pd.DataFrame(all_rows)

        if df.empty:
            return None, "No transactions extracted. Document may not be a valid bank statement."

        # Quality check
        total = len(df)
        with_amounts = df[(df['Debit'] != '') | (df['Credit'] != '')].shape[0]
        if with_amounts / total < 0.5:
            return None, f"Low quality extraction: only {with_amounts}/{total} transactions have amounts"

        # Remove duplicates
        df = df.drop_duplicates(subset=['Date', 'Narration', 'Debit', 'Credit'], keep='first')

        self.log(f"Extracted {len(df)} transactions")
        status = "\n".join(self.status_log)

        if progress_callback:
            progress_callback(1.0, "Complete!")

        return df, status
