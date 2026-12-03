import streamlit as st
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from google.oauth2.credentials import Credentials as UserCredentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
import pdfplumber
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import io

# --- SAYFA AYARLARI ---
st.set_page_config(page_title="Tan Petrol Fatura Onay Sistemi", page_icon="⛽", layout="wide")

# --- CSS / TASARIM ---
st.markdown("""
    <style>
    .main { background-color: #0e1117; }
    .stButton>button { width: 100%; border-radius: 5px; height: 3em; font-weight: bold; }
    .footer { position: fixed; bottom: 10px; width: 100%; text-align: center; color: #bdc3c7; font-size: 16px; font-weight: bold; }
    .warning-text { color: #ff4b4b; font-size: 18px; font-weight: bold; margin-bottom: 10px; }
    </style>
    """, unsafe_allow_html=True)

# --- TÜRKİYE SAATİ ---
def get_turkey_time():
    return datetime.now(ZoneInfo("Europe/Istanbul"))

# --- BAĞLANTILAR (SHEETS & DRIVE) ---
def get_google_services():
    # 1. Google Sheets (Servis Hesabı - Dosya bulma izni dahil)
    scope_sheets = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive"
    ]
    creds_dict = st.secrets["gcp_service_account"]
    sa_creds = Credentials.from_service_account_info(creds_dict, scopes=scope_sheets)
    client = gspread.authorize(sa_creds)
    spreadsheet = client.open("Fatura Sistemi")
    sheet = spreadsheet.sheet1
    users_sheet = spreadsheet.worksheet("Kullanıcılar")
    
    # 2. Google Drive (Kendi Gmail Kotan - OAuth)
    oauth_info = st.secrets["oauth_drive"]
    user_creds = UserCredentials(
        token=None,
        refresh_token=oauth_info["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=oauth_info["client_id"],
        client_secret=oauth_info["client_secret"]
    )
    drive_service = build('drive', 'v3', credentials=user_creds)
    
    return sheet, users_sheet, drive_service

def upload_to_drive(drive_service, file_bytes, filename, mime_type="application/pdf"):
    folder_id = st.secrets["drive"]["folder_id"]
    file_metadata = {
        'name': filename,
        'parents': [folder_id]
    }
    media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype=mime_type, resumable=True)
    uploaded_file = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields='id, webViewLink'
    ).execute()
    
    drive_service.permissions().create(
        fileId=uploaded_file.get('id'),
        body={'type': 'anyone', 'role': 'reader'}
    ).execute()
    
    return uploaded_file.get('webViewLink')

# --- TUTAR FORMATLAMA ---
def parse_tutar(val):
    try:
        if isinstance(val, (int, float)):
            return float(val)
        val = str(val).replace("TL", "").replace("₺", "").strip()
        if not val:
            return 0.0
        
        if "," in val:
            val = val.replace(".", "").replace(",", ".")
        else:
            if val.count(".") > 1:
                val = val.replace(".", "")
            elif val.count(".") == 1 and len(val.split(".")[1]) == 3:
                val = val.replace(".", "")
        return float(val)
    except Exception:
        return 0.0

def format_tl(val):
    try:
        return f"₺ {float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return val

def create_ref_no():
    return f"TAN-{get_turkey_time().strftime('%Y%m%d')}-{os.urandom(2).hex().upper()}"

# --- OCR: PDF OKUMA ---
def extract_data_from_pdf(file_bytes):
    data = {"fatura_no": "", "tarih": "", "tutar": "", "cari": ""}
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            text = ""
            for page in pdf.pages:
                text += (page.extract_text() or "") + "\n"
            
            fno_match = re.search(r"Fatura No\s*:\s*(\w+)", text)
            tarih_match = re.search(r"Tarih\s*:\s*([\d\.-]+)", text)
            tutar_match = re.search(r"(?:Ödenecek Tutar|Vergiler Dahil Toplam Tutar)\s*[:]*\s*([\d\.,]+)", text)
            
            if fno_match:
                data["fatura_no"] = fno_match.group(1)
            if tarih_match:
                data["tarih"] = tarih_match.group(1)
            if tutar_match:
                data["tutar"] = tutar_match.group(1)
            
            lines = text.split("\n")
            if len(lines) > 2:
                data["cari"] = lines[0] if len(lines[0]) > 5 else lines[1]
    except Exception:
        pass
    return data

# --- GİRİŞ EKRANI ---
def login_screen():
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        if os.path.exists("logo.png"):
            st.image("logo.png", width=200)
        st.title("Tan Petrol Tic. ve San. A.Ş.")
        st.subheader("Fatura Onay Sistemi")
        
        with st.form("login_form"):
