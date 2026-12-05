#!/usr/bin/env python3
"""Generate sample data_siswa.xlsx for testing"""
import pandas as pd
from datetime import date

data = [
    {
        "NIS": "1311327300010001",
        "NISN": "0075736913",
        "NIK": "3204064807070002",
        "NAMA": "YASYFA RUMAISHA FAWWAZ",
        "TGL_LAHIR": "2007-07-08",
        "JK": "P",
        "TEMPAT_LAHIR": "CIMAHI",
        "ALAMAT": "Jalan Bojong Indah RT 03 RW 22",
        "ROMBEL": "XII.F-1",
        "NAMA_AYAH": "BAMBANG JATMIKO",
        "NIK_AYAH": "3273162212740001",
        "NAMA_IBU": "YULI HASTUTI",
        "NIK_IBU": "3204065607810012",
        "HP": "6283100818650",
        "CATATAN_WALI_KELAS": "Siswa teladan, rajin belajar"
    },
    {
        "NIS": "1311327300010002",
        "NISN": "0068379765",
        "NIK": "6471052403060007",
        "NAMA": "MERLANZA RIZKI TUMANGGER",
        "TGL_LAHIR": "2006-03-24",
        "JK": "L",
        "TEMPAT_LAHIR": "BALIKPAPAN",
        "ALAMAT": "KOMPLEK SESKOAD JL TANJUNG PURA H-4",
        "ROMBEL": "XII.F-1",
        "NAMA_AYAH": "AYAH TEST",
        "NIK_AYAH": "3204061234560001",
        "NAMA_IBU": "IBU TEST",
        "NIK_IBU": "3204061234560002",
        "HP": "6282198214950",
        "CATATAN_WALI_KELAS": "Perlu bimbingan khusus Matematika"
    },
    {
        "NIS": "1311327300010003",
        "NISN": "0071234567",
        "NIK": "3204061234560003",
        "NAMA": "SITI NURHALIZA",
        "TGL_LAHIR": "2007-01-15",
        "JK": "P",
        "TEMPAT_LAHIR": "BANDUNG",
        "ALAMAT": "Jl. Ciumbuleuit No. 123",
        "ROMBEL": "XII.F-2",
        "NAMA_AYAH": "BUDI SANTOSO",
        "NIK_AYAH": "3204061234560004",
        "NAMA_IBU": "SRI WAHYUNI",
        "NIK_IBU": "3204061234560005",
        "HP": "6281234567890",
        "CATATAN_WALI_KELAS": "Aktif di ekstrakurikuler Pramuka"
    }
]

df = pd.DataFrame(data)
df.to_excel("data_siswa.xlsx", index=False)
print("[OK] data_siswa.xlsx created with 3 sample rows")
print(df.to_string())