"""
Bank Statement Extractor - Streamlit App
Upload a PDF bank statement and download extracted transactions as CSV.
"""

import streamlit as st
import tempfile
import os
from extractor import BankStatementExtractor

st.set_page_config(
    page_title="Bank Statement Extractor",
    page_icon="📊",
    layout="centered"
)

st.title("📊 Bank Statement Extractor")
st.markdown("Upload a PDF bank statement to extract transactions as CSV.")

# File uploader
uploaded_file = st.file_uploader(
    "Choose a PDF file",
    type=["pdf"],
    help="Upload an Indian bank statement in PDF format"
)

if uploaded_file is not None:
    # Save uploaded file to temp location
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp_file:
        tmp_file.write(uploaded_file.getvalue())
        tmp_path = tmp_file.name

    try:
        # Create progress bar
        progress_bar = st.progress(0)
        status_text = st.empty()

        def update_progress(progress: float, message: str):
            progress_bar.progress(progress)
            status_text.text(message)

        # Extract transactions
        extractor = BankStatementExtractor()
        df, status = extractor.extract(tmp_path, progress_callback=update_progress)

        # Clear progress indicators
        progress_bar.empty()
        status_text.empty()

        if df is not None and not df.empty:
            st.success(f"Extracted {len(df)} transactions!")

            # Show preview
            st.subheader("Preview")
            st.dataframe(df, use_container_width=True)

            # Download button
            csv_data = df.to_csv(index=False)
            st.download_button(
                label="Download CSV",
                data=csv_data,
                file_name="transactions.csv",
                mime="text/csv"
            )

            # Show stats
            with st.expander("Statistics"):
                col1, col2, col3 = st.columns(3)
                with col1:
                    st.metric("Total Transactions", len(df))
                with col2:
                    debits = df[df['Debit'] != ''].shape[0]
                    st.metric("Debits", debits)
                with col3:
                    credits = df[df['Credit'] != ''].shape[0]
                    st.metric("Credits", credits)

        else:
            st.error(f"Extraction failed: {status}")

    except Exception as e:
        st.error(f"Error: {str(e)}")

    finally:
        # Cleanup temp file
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

else:
    st.info("Upload a PDF to get started.")

# Footer
st.markdown("---")
st.markdown(
    "<small>Uses Tesseract OCR for text extraction with financial validation.</small>",
    unsafe_allow_html=True
)
