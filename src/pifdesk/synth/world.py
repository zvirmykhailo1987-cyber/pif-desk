# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The SYNTHETIC world: ingredients outside the annexes, raw materials with their suppliers' compositions, and product
templates. Companies and trade names are invented. CAS numbers are the real ones of the substances (checked by their
check digit in the tests); names attached to an annex ingredient through its CAS number are hand-written synonyms,
because CosIng is not used (see data/SOURCES.md).
"""

from __future__ import annotations

from typing import Any

# Ingredients the annex slice does not list, or names of annex ingredients the annexes do not spell out.
PLAIN_INGREDIENTS: list[dict[str, Any]] = [
    {"inci": "Aqua", "cas": ["7732-18-5"], "synonyms": ["Water", "Acqua", "Eau", "Aqua (Water)"]},
    {"inci": "Glycerin", "cas": ["56-81-5"], "synonyms": ["Glycerol", "Glicerina"]},
    {"inci": "Cetearyl Alcohol", "cas": ["67762-27-0"], "synonyms": ["Alcool cetostearilico"]},
    {"inci": "Sodium Laureth Sulfate", "cas": ["9004-82-4"], "synonyms": ["SLES"]},
    {"inci": "Cocamidopropyl Betaine", "cas": ["61789-40-0"], "synonyms": []},
    {"inci": "Sodium Chloride", "cas": ["7647-14-5"], "synonyms": ["Cloruro di sodio"]},
    {"inci": "Citric Acid", "cas": ["77-92-9"], "synonyms": ["Acido citrico"]},
    {"inci": "Xanthan Gum", "cas": ["11138-66-2"], "synonyms": ["Gomma xantana"]},
    {"inci": "Caprylic/Capric Triglyceride", "cas": ["65381-09-1"], "synonyms": []},
    {"inci": "Tocopherol", "cas": ["59-02-9"], "synonyms": ["Vitamin E", "Vitamina E"]},
    {"inci": "Ethylhexylglycerin", "cas": ["70445-33-9"], "synonyms": []},
    {"inci": "Butyrospermum Parkii Butter", "cas": ["91080-23-8"], "synonyms": ["Shea Butter", "Burro di karité"]},
    {"inci": "Dimethicone", "cas": ["9006-65-9"], "synonyms": []},
    {"inci": "Glyceryl Stearate", "cas": ["31566-31-1"], "synonyms": []},
    {"inci": "Panthenol", "cas": ["81-13-0"], "synonyms": ["Provitamin B5", "Provitamina B5"]},
    {"inci": "Hydrated Silica", "cas": ["7631-86-9"], "synonyms": []},
    {"inci": "Sorbitol", "cas": ["50-70-4"], "synonyms": []},
    {"inci": "Cellulose Gum", "cas": ["9004-32-4"], "synonyms": []},
    {"inci": "Isopropyl Myristate", "cas": ["110-27-0"], "synonyms": []},
    {"inci": "Cera Alba", "cas": ["8012-89-3"], "synonyms": ["Beeswax", "Cera d'api"]},
    {"inci": "Ricinus Communis Seed Oil", "cas": ["8001-79-4"], "synonyms": ["Castor Oil", "Olio di ricino"]},
    {"inci": "Octyldodecanol", "cas": ["5333-42-6"], "synonyms": []},
    {"inci": "Butylene Glycol", "cas": ["107-88-0"], "synonyms": []},
    # 'Alcohol' is an INCI name of its own (undenatured ethanol), not a synonym of 'Alcohol Denat.'
    {"inci": "Alcohol Denat.", "cas": ["64-17-5"], "synonyms": ["Alcool denaturato"]},
    {"inci": "Alcohol", "cas": ["64-17-5"], "synonyms": ["Ethanol", "Alcool", "Alcol etilico"]},
    {"inci": "Parfum", "cas": [], "synonyms": ["Fragrance", "Profumo", "Parfum (Fragrance)"]},
    {"inci": "Di-HEMA Trimethylhexyl Dicarbamate", "cas": ["72869-86-4"], "synonyms": []},
    {"inci": "Aloe Barbadensis Leaf Juice", "cas": ["85507-69-3"], "synonyms": ["Aloe vera"]},
    {"inci": "Allantoin", "cas": ["97-59-6"], "synonyms": []},
    {"inci": "Niacinamide", "cas": ["98-92-0"], "synonyms": ["Vitamin B3"]},
    {"inci": "Carbomer", "cas": ["9003-01-4"], "synonyms": []},
    {"inci": "Isododecane", "cas": ["31807-55-3"], "synonyms": []},
    {"inci": "Sodium Saccharin", "cas": ["128-44-9"], "synonyms": ["Saccarina sodica"]},
    {"inci": "Menthol", "cas": ["89-78-1"], "synonyms": []},
    {"inci": "Talc", "cas": ["14807-96-6"], "synonyms": ["Talco"]},
    {"inci": "Mica", "cas": ["12001-26-2"], "synonyms": []},
    {"inci": "Copernicia Cerifera Cera", "cas": ["8015-86-9"], "synonyms": ["Carnauba Wax"]},
    {"inci": "Hydrogenated Polyisobutene", "cas": ["68937-10-0"], "synonyms": []},
    # names of annex ingredients the annex tables do not spell out (attached through the CAS number)
    {"inci": "Zinc Pyrithione", "cas": ["13463-41-7"], "synonyms": ["Piritione di zinco"]},
    {"inci": "Sodium Hydroxide", "cas": ["1310-73-2"], "synonyms": ["Idrossido di sodio"]},
    {"inci": "Potassium Sorbate", "cas": ["24634-61-5"], "synonyms": ["Sorbato di potassio"]},
    {"inci": "Phenoxyethanol", "cas": ["122-99-6"], "synonyms": ["Fenossietanolo", "2-Phenoxyethanol"]},
    # not 'BHA' for salicylic acid: that is the INCI name of butylated hydroxyanisole
    {"inci": "Salicylic Acid", "cas": ["69-72-7"], "synonyms": ["Acido salicilico"]},
    {"inci": "Sodium Fluoride", "cas": ["7681-49-4"], "synonyms": ["Fluoruro di sodio"]},
    {"inci": "Trimethylbenzoyl Diphenylphosphine Oxide", "cas": ["75980-60-8"], "synonyms": ["TPO"]},
]

SUPPLIERS = {
    "S1": "Chimica Esempio Nord S.r.l. (fittizio)",
    "S2": "Ingredienti Sintetici del Lago S.p.A. (fittizio)",
    "S3": "Example Aromatics B.V. (fictional)",
    "S4": "Laboratori Immaginari S.n.c. (fittizio)",
}

# Raw materials as their (synthetic) safety data sheets describe them: exact percentages or the ranges of section 3.
RAW_MATERIALS: dict[str, dict[str, Any]] = {
    "RM-101": {"trade_name": "Conservo PE-90", "supplier": "S1", "composition": [
        {"inci": "Phenoxyethanol", "cas": "122-99-6", "pct": "90", "function": "conservante"},
        {"inci": "Ethylhexylglycerin", "cas": "70445-33-9", "pct": "10", "function": "umettante"}]},
    "RM-102": {"trade_name": "Conservo Blend R", "supplier": "S2", "composition": [
        {"inci": "Phenoxyethanol", "cas": "122-99-6", "range": ["60", "100"], "function": "conservante"}]},
    "RM-103": {"trade_name": "Base Lavante SL-27", "supplier": "S2", "composition": [
        {"inci": "Aqua", "cas": "7732-18-5", "pct": "73"},
        {"inci": "Sodium Laureth Sulfate", "cas": "9004-82-4", "pct": "27", "function": "tensioattivo"}]},
    "RM-104": {"trade_name": "Betaina C-30", "supplier": "S2", "composition": [
        {"inci": "Aqua", "cas": "7732-18-5", "pct": "70"},
        {"inci": "Cocamidopropyl Betaine", "cas": "61789-40-0", "pct": "30", "function": "tensioattivo"}]},
    "RM-105": {"trade_name": "Fragranza Agrumi F-12", "supplier": "S3", "composition": [
        {"inci": "Parfum", "cas": "", "pct": "97", "function": "profumo"},
        {"inci": "Linalool", "cas": "78-70-6", "pct": "2", "function": "profumo"},
        {"inci": "Geraniol", "cas": "106-24-1", "pct": "1", "function": "profumo"}]},
    "RM-106": {"trade_name": "Emulsionante GS", "supplier": "S1", "composition": [
        {"inci": "Glyceryl Stearate", "cas": "31566-31-1", "pct": "60", "function": "emulsionante"},
        {"inci": "Cetearyl Alcohol", "cas": "67762-27-0", "pct": "40", "function": "emulsionante"}]},
    "RM-107": {"trade_name": "Antiforfora ZP-48", "supplier": "S4", "composition": [
        {"inci": "Zinc Pyrithione", "cas": "13463-41-7", "pct": "48", "function": "antiforfora"},
        {"inci": "Aqua", "cas": "7732-18-5", "pct": "52"}]},
    "RM-108": {"trade_name": "Fotoiniziatore UV-T", "supplier": "S4", "composition": [
        {"inci": "Trimethylbenzoyl Diphenylphosphine Oxide", "cas": "75980-60-8", "pct": "100", "function": "fotoiniziatore"}]},
    "RM-109": {"trade_name": "Resina Unghie UR-1", "supplier": "S4", "composition": [
        {"inci": "Di-HEMA Trimethylhexyl Dicarbamate", "cas": "72869-86-4", "pct": "70", "function": "filmogeno"},
        {"inci": "HEMA", "cas": "868-77-9", "pct": "30", "function": "filmogeno"}]},
    "RM-110": {"trade_name": "Filtro Sole HS", "supplier": "S1", "composition": [
        {"inci": "Homosalate", "cas": "118-56-9", "pct": "100", "function": "filtro UV"}]},
    "RM-111": {"trade_name": "Filtro Sole OC", "supplier": "S1", "composition": [
        {"inci": "Octocrylene", "cas": "6197-30-4", "pct": "100", "function": "filtro UV"}]},
    "RM-112": {"trade_name": "Base Dentale SIL", "supplier": "S2", "composition": [
        {"inci": "Hydrated Silica", "cas": "7631-86-9", "pct": "100", "function": "abrasivo"}]},
    "RM-113": {"trade_name": "Fragranza Fiori F-30", "supplier": "S3", "composition": [
        {"inci": "Parfum", "cas": "", "range": ["80", "95"], "function": "profumo"},
        {"inci": "Linalool", "cas": "78-70-6", "range": ["5", "10"], "function": "profumo"},
        {"inci": "Eugenol", "cas": "97-53-0", "range": ["0.5", "1"], "function": "profumo"}]},
}  # fmt: skip

# Product templates: (name or RM code, % w/w, function). Aqua closes each formula to exactly 100 %.
TEMPLATES: dict[str, list[tuple[str, str, str]]] = {
    "shampoo": [("RM-103", "30", ""), ("RM-104", "10", ""), ("Sodium Chloride", "1.2", "viscosizzante"),
                ("Citric Acid", "0.3", "regolatore di pH"), ("RM-101", "0.8", ""), ("Panthenol", "0.5", "condizionante")],
    "shower_gel": [("RM-103", "35", ""), ("RM-104", "8", ""), ("Glycerin", "2", "umettante"), ("Sodium Chloride", "1",
                   "viscosizzante"), ("RM-101", "0.9", ""), ("Citric Acid", "0.2", "regolatore di pH")],
    "face_cream": [("RM-106", "5", ""), ("Caprylic/Capric Triglyceride", "8", "emolliente"), ("Glycerin", "4", "umettante"),
                   ("Butyrospermum Parkii Butter", "2", "emolliente"), ("Niacinamide", "2", "condizionante"),
                   ("Tocopherol", "0.5", "antiossidante"), ("Xanthan Gum", "0.3", "viscosizzante"), ("RM-101", "0.9", "")],
    "body_lotion": [("RM-106", "4", ""), ("Isopropyl Myristate", "5", "emolliente"), ("Glycerin", "3", "umettante"),
                    ("Dimethicone", "1.5", "emolliente"), ("Allantoin", "0.2", "lenitivo"), ("RM-101", "0.8", "")],
    "sunscreen": [("RM-106", "4", ""), ("Caprylic/Capric Triglyceride", "6", "emolliente"), ("RM-111", "8", ""),
                  ("RM-110", "5", ""), ("Glycerin", "3", "umettante"), ("Xanthan Gum", "0.3", "viscosizzante"), ("RM-101", "0.8", "")],
    "toothpaste": [("Sorbitol", "30", "umettante"), ("RM-112", "18", ""), ("Glycerin", "10", "umettante"),
                   ("Cellulose Gum", "1", "viscosizzante"), ("Sodium Saccharin", "0.2", "aroma"), ("Menthol", "0.3", "aroma")],
    "lipstick": [("Ricinus Communis Seed Oil", "45", "emolliente"), ("Octyldodecanol", "20", "emolliente"),
                 ("Cera Alba", "12", "strutturante"), ("Copernicia Cerifera Cera", "6", "strutturante"),
                 ("Hydrogenated Polyisobutene", "10", "emolliente"), ("Tocopherol", "0.5", "antiossidante")],
    "nail_gel": [("RM-109", "92", ""), ("Isododecane", "5", "solvente")],
    "body_lotion_baby": [("RM-106", "4", ""), ("Glycerin", "3", "umettante"), ("Butyrospermum Parkii Butter", "3", "emolliente"),
                         ("Allantoin", "0.2", "lenitivo"), ("RM-101", "0.7", "")],
}  # fmt: skip
KIND_OF_TEMPLATE = {"body_lotion_baby": "body_lotion"}

# INN / USAN and trade-language names of annex substances, HAND-WRITTEN (CosIng is not used). Each attaches to the
# ingredient that already carries the CAS number in the loaded annexes, and is skipped when none does.
INN_NAMES: list[dict[str, Any]] = [
    {"inci": "Avobenzone", "cas": ["70356-09-1"], "synonyms": [], "attach_only": True},
    {"inci": "Octinoxate", "cas": ["5466-77-3"], "synonyms": [], "attach_only": True},
    {"inci": "Oxybenzone", "cas": ["131-57-7"], "synonyms": [], "attach_only": True},
    {"inci": "Octisalate", "cas": ["118-60-5"], "synonyms": [], "attach_only": True},
    {"inci": "Ensulizole", "cas": ["27503-81-7"], "synonyms": [], "attach_only": True},
    {"inci": "Ecamsule", "cas": ["92761-26-7"], "synonyms": [], "attach_only": True},
    {"inci": "Bemotrizinol", "cas": ["187393-00-6"], "synonyms": [], "attach_only": True},
    {"inci": "Bisoctrizole", "cas": ["103597-45-1"], "synonyms": [], "attach_only": True},
    {"inci": "Enzacamene", "cas": ["36861-47-9"], "synonyms": ["4-MBC"], "attach_only": True},
    {"inci": "Sulisobenzone", "cas": ["4065-45-6"], "synonyms": [], "attach_only": True},
    {"inci": "Iscotrizinol", "cas": ["154702-15-5"], "synonyms": [], "attach_only": True},
    {"inci": "Amiloxate", "cas": ["71617-10-2"], "synonyms": [], "attach_only": True},
    {"inci": "Padimate O", "cas": ["21245-02-3"], "synonyms": [], "attach_only": True},
    {"inci": "Methylisothiazolinone", "cas": ["2682-20-4"], "synonyms": ["MIT", "MI"], "attach_only": True},
    {"inci": "DMDM Hydantoin", "cas": ["6440-58-0"], "synonyms": [], "attach_only": True},
    {"inci": "Chlorhexidine", "cas": ["55-56-1"], "synonyms": [], "attach_only": True},
    {"inci": "PPD", "cas": ["106-50-3"], "synonyms": ["Para-phenylenediamine", "para-fenilendiammina"], "attach_only": True},
    {"inci": "Hydroquinone", "cas": ["123-31-9"], "synonyms": ["Idrochinone"], "attach_only": True},
    {"inci": "Resorcinol", "cas": ["108-46-3"], "synonyms": ["Resorcina", "Resorcinolo"], "attach_only": True},
    {"inci": "IPBC", "cas": ["55406-53-6"], "synonyms": ["Iodopropinil butilcarbammato"], "attach_only": True},
    {"inci": "BHT", "cas": ["128-37-0"], "synonyms": ["Butylated Hydroxytoluene"], "attach_only": True},
    {"inci": "Triclosan", "cas": ["3380-34-5"], "synonyms": ["Triclosano"], "attach_only": True},
]
