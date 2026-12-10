from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path


router = APIRouter(tags=["PharmaDispo"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

PHARMACIES = [
    {
        "id": 1,
        "nom": "Pharmacie du Plateau",
        "adresse": "Boulevard Nangui Abrogoua, Plateau",
        "ville": "Abidjan",
        "distance": "0,8 km",
        "telephone": "+225 27 20 22 18 40",
        "statut": "Ouverte",
        "garde": True,
        "latitude": 5.3286,
        "longitude": -4.0130,
        "horaires": "Lun-Dim: 07:30 - 23:30",
        "stocks": [
            {"nom": "Doliprane 1000 mg", "cip": "3400930123456", "statut": "Disponible", "maj": "Aujourd'hui, 09:42"},
            {"nom": "Amoxicilline 1 g", "cip": "3400930456789", "statut": "Faible", "maj": "Aujourd'hui, 08:15"},
            {"nom": "Smecta 3 g", "cip": "3400930789012", "statut": "Indisponible", "maj": "Hier, 18:20"},
        ],
    },
    {
        "id": 2,
        "nom": "Pharmacie les Cocotiers",
        "adresse": "Rue des Jardins, Cocody",
        "ville": "Abidjan",
        "distance": "1,4 km",
        "telephone": "+225 27 22 44 51 10",
        "statut": "Ouverte",
        "garde": False,
        "latitude": 5.3528,
        "longitude": -3.9924,
        "horaires": "Lun-Sam: 08:00 - 20:30",
        "stocks": [
            {"nom": "Doliprane 1000 mg", "cip": "3400930123456", "statut": "Disponible", "maj": "Aujourd'hui, 10:05"},
            {"nom": "Amoxicilline 1 g", "cip": "3400930456789", "statut": "Disponible", "maj": "Aujourd'hui, 09:30"},
        ],
    },
    {
        "id": 3,
        "nom": "Pharmacie Bon Secours",
        "adresse": "Boulevard de Marseille, Marcory",
        "ville": "Abidjan",
        "distance": "2,1 km",
        "telephone": "+225 27 21 35 67 89",
        "statut": "Fermée",
        "garde": True,
        "latitude": 5.2921,
        "longitude": -3.9764,
        "horaires": "Garde: 20:30 - 07:30",
        "stocks": [
            {"nom": "Doliprane 1000 mg", "cip": "3400930123456", "statut": "Faible", "maj": "Hier, 21:10"},
        ],
    },
]


@router.get("/pharmacies", response_class=HTMLResponse)
def recherche_pharmacies(request: Request):
    return templates.TemplateResponse(
        request,
        "pharma_search.html",
        {"pharmacies": PHARMACIES, "page": "recherche"},
    )


@router.get("/pharmacies/{pharmacy_id}", response_class=HTMLResponse)
def fiche_pharmacie(request: Request, pharmacy_id: int):
    pharmacie = next((item for item in PHARMACIES if item["id"] == pharmacy_id), None)
    if pharmacie is None:
        return templates.TemplateResponse(
            request,
            "pharma_404.html",
            {"page": "recherche"},
            status_code=404,
        )
    return templates.TemplateResponse(
        request,
        "pharma_detail.html",
        {"pharmacie": pharmacie, "page": "recherche"},
    )


@router.get("/espace-pharmacien", response_class=HTMLResponse)
def espace_pharmacien(request: Request):
    return templates.TemplateResponse(
        request,
        "pharma_login.html",
        {"page": "pharmacien"},
    )


@router.get("/espace-pharmacien/tableau-de-bord", response_class=HTMLResponse)
def tableau_de_bord_pharmacien(request: Request):
    pharmacie = PHARMACIES[0]
    return templates.TemplateResponse(
        request,
        "pharma_dashboard.html",
        {"pharmacie": pharmacie, "page": "pharmacien"},
    )


@router.get("/administration/pharmacies", response_class=HTMLResponse)
def administration_pharmacies(request: Request):
    return templates.TemplateResponse(
        request,
        "pharma_admin.html",
        {"pharmacies": PHARMACIES, "page": "administration"},
    )
