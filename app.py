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
    # 1. Google Sheets (Servis Hesabı)
    scope_sheets = ["https://www.googleapis.com/auth/spreadsheets"]
    creds_dict = st.secrets["gcp_service_account"]
    sa_creds = Credentials.from_service_account_info(creds_dict, scopes=scope_sheets)
    client = gspread.authorize(sa_creds)
    sheet = client.open("Fatura Sistemi").sheet1
    users_sheet = client.open("Fatura Sistemi").worksheet("Kullanıcılar")
    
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
            user = st.text_input("Kullanıcı Adı")
            pw = st.text_input("Şifre", type="password")
            submit = st.form_submit_button("Giriş Yap")
            
            if submit:
                _, users_sheet, _ = get_google_services()
                users_df = pd.DataFrame(users_sheet.get_all_records())
                users_df['Username'] = users_df['Username'].astype(str)
                users_df['Password'] = users_df['Password'].astype(str)
                
                match = users_df[(users_df['Username'] == str(user)) & (users_df['Password'] == str(pw))]
                if not match.empty:
                    st.session_state.logged_in = True
                    st.session_state.user_data = match.iloc[0].to_dict()
                    st.rerun()
                else:
                    st.error("Kullanıcı adı veya şifre hatalı!")

# --- ANA UYGULAMA ---
def main():
    if 'logged_in' not in st.session_state:
        login_screen()
        return

    user_info = st.session_state.user_data
    sheet, users_sheet, drive_service = get_google_services()
    
    raw_data = sheet.get_all_values()
    if len(raw_data) > 1:
        df = pd.DataFrame(raw_data[1:], columns=raw_data[0])
        df['GSheet_Row'] = df.index + 2
        df = df[df['Fatura No'].astype(str).str.strip() != '']
        if 'Tutar' in df.columns:
            df['Tutar'] = df['Tutar'].apply(parse_tutar)
    else:
        df = pd.DataFrame(columns=raw_data[0] if raw_data else [])

    # --- SIDEBAR ---
    with st.sidebar:
        if os.path.exists("logo.png"):
            st.image("logo.png", use_container_width=True)
        st.write(f"👤 **Hoş Geldiniz:**\n{user_info['RealName']}")
        st.write(f"🔑 **Yetki:** {user_info['Role']}")
        st.markdown("---")
        if st.button("Şifremi Değiştir"):
            st.session_state.show_pw_change = True
        if st.button("Çıkış Yap"):
            del st.session_state.logged_in
            st.rerun()
        st.markdown("<div class='footer'>Geliştirici: SMMM Caner KURT</div>", unsafe_allow_html=True)

    if st.session_state.get('show_pw_change'):
        with st.expander("🔐 Şifre Değiştir", expanded=True):
            new_pw = st.text_input("Yeni Şifre", type="password")
            if st.button("Kaydet"):
                if len(new_pw) < 4:
                    st.warning("Şifre en az 4 karakter olmalı.")
                else:
                    users_all = pd.DataFrame(users_sheet.get_all_records())
                    idx = users_all[users_all['Username'] == user_info['Username']].index[0] + 2
                    users_sheet.update_cell(idx, 2, str(new_pw))
                    st.success("Şifre güncellendi! Lütfen çıkış yapıp tekrar girin.")
                    st.session_state.show_pw_change = False

    # ---------------------------------------------------------
    # 1. MUHASEBE EKRANI
    # ---------------------------------------------------------
    if user_info['Role'] == "Muhasebe":
        tab1, tab2 = st.tabs(["📤 Yeni Fatura Yükle", "🗂️ Fatura Arşivi ve Ek Dosyalar"])
        
        with tab1:
            if 'upload_key' not in st.session_state:
                st.session_state.upload_key = 0
            uploaded_file = st.file_uploader("Fatura PDF'ini Seçin", type="pdf", key=f"file_{st.session_state.upload_key}")
            
            ocr_data = {"fatura_no": "", "cari": "", "tarih": "", "tutar": ""}
            file_bytes = None
            if uploaded_file:
                file_bytes = uploaded_file.getvalue()
                ocr_data = extract_data_from_pdf(file_bytes)
                
            col1, col2 = st.columns(2)
            f_no = col1.text_input("Fatura No", value=ocr_data["fatura_no"])
            f_cari = col2.text_input("Cari Ünvan", value=ocr_data["cari"])
            f_tarih = col1.text_input("Fatura Tarihi (Gün.Ay.Yıl)", value=ocr_data["tarih"])
            f_tutar = col2.text_input("Tutar (Örn: 326,51)", value=ocr_data["tutar"])
            f_not = st.text_area("Muhasebe Notu")

            if f_no and not df.empty and f_no in df['Fatura No'].values:
                st.markdown(f"<div class='warning-text'>🚨 DİKKAT: {f_no} nolu fatura sistemde zaten var!</div>", unsafe_allow_html=True)

            if st.button("🚀 Faturayı Onaya Gönder", use_container_width=True):
                if not uploaded_file:
                    st.error("Lütfen bir fatura PDF'i yükleyin!")
                else:
                    with st.spinner("Fatura Google Drive'a yükleniyor..."):
                        try:
                            temiz_tarih = f_tarih.replace("-", ".").replace("/", ".")
                            su_an = get_turkey_time().strftime("%d.%m.%Y %H:%M")
                            
                            drive_link = upload_to_drive(drive_service, file_bytes, f"{f_no}_{uploaded_file.name}")
                            
                            yeni_satir = [
                                temiz_tarih, su_an, f_no, f_cari, parse_tutar(f_tutar),
                                "Murat Onayı Bekleniyor",
                                f_not, "", "", "", drive_link, "", ""
                            ]
                            sheet.append_row(yeni_satir)
                            st.success("Fatura başarıyla Google Drive'a kaydedildi ve Murat onayına gönderildi!")
                            st.session_state.upload_key += 1
                            st.rerun()
                        except Exception as e:
                            st.error(f"Hata oluştu: {e}")

        with tab2:
            st.subheader("🗂️ Geçmiş Faturalar ve Onaycı Ekleri")
            if not df.empty:
                for i, row in df.iloc[::-1].iterrows():
                    with st.expander(f"📄 {row['Fatura No']} - {row['Cari']} | Durum: {row['Durum']}", expanded=False):
                        c1, c2 = st.columns(2)
                        with c1:
                            st.markdown(f"**Tutar:** {format_tl(row['Tutar'])}")
                            st.markdown(f"**Tarih:** {row.get('Fatura Tarihi', '')}")
                            st.markdown(f"**Ref No:** {row.get('Referans No', '-')}")
                            st.markdown("---")
                            murat_not = str(row.get('Murat Notu', '')).strip()
                            caner_not = str(row.get('Caner Notu', '')).strip()
                            tanil_not = str(row.get('Tanıl Notu', '')).strip()
                            if murat_not:
                                st.markdown(f"🗣️ **Murat:** {murat_not}")
                            if caner_not:
                                st.markdown(f"🗣️ **Caner:** {caner_not}")
                            if tanil_not:
                                st.markdown(f"🗣️ **Tanıl:** {tanil_not}")
                        
                        with c2:
                            fatura_link = str(row.get('Fatura PDF', '')).strip()
                            if fatura_link.startswith("http"):
                                st.link_button("📄 Orijinal Faturayı Aç (Drive)", fatura_link, use_container_width=True)
                            
                            ek_linkleri = str(row.get('Ek Dosya', '')).strip()
                            if ek_linkleri:
                                for idx_ek, link in enumerate([e.strip() for e in ek_linkleri.split("|") if e.strip()]):
                                    if link.startswith("http"):
                                        st.link_button(f"📎 Onaycı Ekini Aç #{idx_ek+1}", link, use_container_width=True)

            st.markdown("---")
            st.subheader("📊 Tüm Kayıtlar Tablosu")
            if not df.empty:
                output = io.BytesIO()
                with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
                    df.drop(columns=['GSheet_Row'], errors='ignore').to_excel(writer, index=False, sheet_name='Faturalar')
                st.download_button(
                    label="📥 Tüm Listeyi Excel Olarak İndir",
                    data=output.getvalue(),
                    file_name=f"Rapor_{get_turkey_time().strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )
                st.dataframe(df.drop(columns=['GSheet_Row'], errors='ignore').style.format({"Tutar": format_tl}), use_container_width=True)

    # ---------------------------------------------------------
    # 2. ONAYCI EKRANLARI (MURAT -> CANER -> TANIL)
    # ---------------------------------------------------------
    else:
        st.header("📋 Onayınızda Bekleyen Faturalar")
        bekleyenler = df[df['Durum'] == f"{user_info['RealName']} Onayı Bekleniyor"]
        
        if bekleyenler.empty:
            st.success("🎉 Harika! Şu an onayınızı bekleyen fatura bulunmuyor.")
        else:
            for i, row in bekleyenler.iterrows():
                with st.expander(f"📄 {row['Cari']} - {format_tl(row['Tutar'])} (Fatura No: {row['Fatura No']})", expanded=False):
                    c1, c2 = st.columns(2)
                    
                    with c1:
                        st.markdown(f"**Fatura Tarihi:** {row['Fatura Tarihi']}")
                        if row.get('Muhasebe Notu'):
                            st.markdown(f"**Muhasebe Notu:** *{row['Muhasebe Notu']}*")
                        
                        try:
                            yukleme_t = datetime.strptime(str(row['Sisteme Yüklenme Zamanı']), "%d.%m.%Y %H:%M")
                            fark = get_turkey_time().replace(tzinfo=None) - yukleme_t
                            st.markdown(f"⏳ **Geçen Süre:** {fark.days} gün, {fark.seconds//3600} saat")
                        except Exception:
                            pass
                    
                    with c2:
                        fatura_link = str(row.get('Fatura PDF', '')).strip()
                        if fatura_link.startswith("http"):
                            st.link_button("📄 Orijinal Faturayı Aç / İndir", fatura_link, use_container_width=True)
                        else:
                            st.warning("Fatura linki bulunamadı.")

                        ek_linkleri = str(row.get('Ek Dosya', '')).strip()
                        if ek_linkleri:
                            for idx_ek, link in enumerate([e.strip() for e in ek_linkleri.split("|") if e.strip()]):
                                if link.startswith("http"):
                                    st.link_button(f"📎 Eki Aç #{idx_ek+1}", link, use_container_width=True)

                        st.markdown("---")
                        murat_not = str(row.get('Murat Notu', '')).strip()
                        caner_not = str(row.get('Caner Notu', '')).strip()
                        tanil_not = str(row.get('Tanıl Notu', '')).strip()
                        if murat_not:
                            st.markdown(f"🗣️ **Murat:** {murat_not}")
                        if caner_not:
                            st.markdown(f"🗣️ **Caner:** {caner_not}")
                        if tanil_not:
                            st.markdown(f"🗣️ **Tanıl:** {tanil_not}")
                    
                    st.markdown("---")
                    ek_belge = st.file_uploader("📎 Ek Yükleyebilirsiniz (Sözleşme, Rapor vb.)", key=f"ek_up_{i}")
                    onay_notu = st.text_input("Notunuz:", key=f"not_{i}")
                    
                    col_onay, col_red, col_iade = st.columns(3)
                    
                    col_idx = 8 if "Murat" in user_info['RealName'] else (9 if "Caner" in user_info['RealName'] else 10)
                    
                    if col_onay.button("✅ ONAYLA", key=f"ok_{i}", use_container_width=True):
                        with st.spinner("İşleniyor..."):
                            idx = row['GSheet_Row']
                            next_status = ""
                            ref_no = ""
                            
                            if "Murat" in user_info['RealName']:
                                next_status = "Caner Onayı Bekleniyor"
                            elif "Caner" in user_info['RealName']:
                                next_status = "Tanıl Onayı Bekleniyor"
                            elif "Tanıl" in user_info['RealName']:
                                next_status = "Tamamlandı"
                                ref_no = create_ref_no()
                            
                            sheet.update_cell(idx, 6, next_status)
                            sheet.update_cell(idx, col_idx, onay_notu)
                            if ref_no:
                                sheet.update_cell(idx, 13, ref_no)
                            
                            if ek_belge:
                                isim_temiz = ek_belge.name.replace(" ", "_").replace("|", "")
                                ek_isim = f"EK_{row['Fatura No']}_{user_info['RealName'].split()[0]}_{isim_temiz}"
                                ek_drive_link = upload_to_drive(drive_service, ek_belge.getvalue(), ek_isim, ek_belge.type)
                                
                                mevcut_ekler = str(row.get('Ek Dosya', '')).strip()
                                yeni_ek_listesi = f"{mevcut_ekler} | {ek_drive_link}" if mevcut_ekler else ek_drive_link
                                sheet.update_cell(idx, 12, yeni_ek_listesi)
                            
                            st.success("Onaylandı!")
                            st.rerun()

                    if col_red.button("❌ REDDET", key=f"red_{i}", use_container_width=True):
                        idx = row['GSheet_Row']
                        sheet.update_cell(idx, 6, "Reddedildi")
                        if onay_notu:
                            sheet.update_cell(idx, col_idx, f"RED: {onay_notu}")
                        st.error("Reddedildi.")
                        st.rerun()

                    with col_iade:
                        iade_listesi = ["Muhasebe"]
                        if "Caner" in user_info['RealName']:
                            iade_listesi = ["Muhasebe", "Murat"]
                        elif "Tanıl" in user_info['RealName']:
                            iade_listesi = ["Muhasebe", "Murat", "Caner"]

                        kime = st.selectbox("Kime İade Edilecek?", iade_listesi, key=f"iade_kime_{i}")
                        
                        if st.button("↪️ GERİ GÖNDER", key=f"iade_btn_{i}", use_container_width=True):
                            idx = row['GSheet_Row']
                            target_status = f"{kime} Onayı Bekleniyor" if kime != "Muhasebe" else "Muhasebe'ye Geri Gönderildi"
                            
                            sheet.update_cell(idx, 6, target_status)
                            sheet.update_cell(idx, col_idx, f"↪️ İADE NOTU ({kime}'e): {onay_notu}")
                            
                            st.warning(f"Fatura {kime} personeline iade edildi.")
                            st.rerun()

    # --- ORTAK ALAN: TÜM KAYITLAR ARŞİVİ ---
    st.markdown("---")
    if user_info['Role'] != "Muhasebe":
        st.subheader("📊 Tüm Fatura Kayıtları (Arşiv Listesi)")
        if not df.empty:
            st.dataframe(df.drop(columns=['GSheet_Row'], errors='ignore').style.format({"Tutar": format_tl}), use_container_width=True)

if __name__ == "__main__":
    main()
