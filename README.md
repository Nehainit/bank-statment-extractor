# Bank Statement Extractor

A Streamlit web app that extracts transactions from bank statement PDFs and exports them to CSV.

## Features

- Upload PDF bank statements
- Automatic transaction extraction using OCR (Tesseract)
- Preview extracted transactions in a table
- Download results as CSV

## Installation

1. Install Python dependencies:
```bash
pip install -r requirements.txt
```

2. Install system dependencies (macOS):
```bash
brew install tesseract poppler
```

## Usage

Run the Streamlit app:
```bash
streamlit run app.py
```

Then open http://localhost:8501 in your browser.

## Requirements

- Python 3.8+
- Tesseract OCR
- Poppler (for PDF to image conversion)
