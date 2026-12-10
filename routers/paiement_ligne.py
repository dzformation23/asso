import os
import uuid
import logging
from pathlib import Path
from datetime import date, datetime
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from database import get_db
from models import Cotisation, Evenement, Membre, TransactionPaiement
from config_utils import get_config_paiement

try:
    from routers.caisse import synchroniser_cotisation_caisse
    from routers.cotisations import generer_reference
except ModuleNotFoundError:
    from caisse import synchroniser_cotisation_caisse
    from cotisations import generer_reference


router = APIRouter(prefix="/paiement", tags=["Paiement en ligne"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

WAVE_BUSINESS_LINK = os.getenv("WAVE_BUSINESS_LINK", "").rstrip("/")
CINETPAY_API_KEY = os.getenv("CINETPAY_API_KEY", "")
CINETPAY_SITE_ID = os.getenv("CINETPAY_SITE_ID", "")
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
logger = logging.getLogger("uvicorn.error")

TYPES_AUTORISES = {"Mensuelle", "Adhésion", "Exceptionnelle"}


def _finaliser_transaction_payee(
    db: Session, txn: TransactionPaiement, operateur: Optional[str] = None
) -> Cotisation:
    """Transforme une transaction payée en Cotisation + Entrée en Caisse (idempotent)."""
    if txn.statut == "PAYE" and txn.cotisation_id:
        existante = db.query(Cotisation).filter(Cotisation.id == txn.cotisation_id).first()
        if existante:
            return existante

    date_paie = date.today()
    periode_val = txn.periode or date_paie.strftime("%Y-%m")
    canal = operateur or txn.operateur or txn.fournisseur

    cotisation = Cotisation(
        reference=generer_reference(db, date_paie),
        membre_id=txn.membre_id,
        evenement_id=txn.evenement_id,
        type_cotisation=txn.type_cotisation,
        periode=periode_val,
        montant=float(txn.montant),
        mode_paiement=canal,
        date_paiement=date_paie,
        observation=f"Paiement en ligne {txn.fournisseur} • Réf: {txn.transaction_id}",
    )
    db.add(cotisation)
    db.flush()
    db.refresh(cotisation)

    synchroniser_cotisation_caisse(db, cotisation, utilisateur_id=None)

    txn.statut = "PAYE"
    txn.operateur = canal
    txn.cotisation_id = cotisation.id
    txn.date_validation = datetime.utcnow()
    db.commit()
    return cotisation


def _verifier_statut_cinetpay(
    transaction_id: str,
    api_key: Optional[str] = None,
    site_id: Optional[str] = None,
) -> dict:
    """Interroge l'API CinetPay /v2/payment/check pour certifier le paiement."""
    api_key = api_key or CINETPAY_API_KEY
    site_id = site_id or CINETPAY_SITE_ID
    payload = {
        "apikey": api_key,
        "site_id": site_id,
        "transaction_id": transaction_id,
    }
    with httpx.Client(timeout=15.0) as client:
        resp = client.post("https://api-checkout.cinetpay.com/v2/payment/check", json=payload)
        resp.raise_for_status()
        return resp.json()


@router.get("", response_class=HTMLResponse)
def page_paiement_en_ligne(
    request: Request,
    erreur: Optional[str] = None,
    succes_id: Optional[int] = None,
    txn_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    config_paiement = get_config_paiement(db)
    cinetpay_api_key = config_paiement["cinetpay_api_key"]
    cinetpay_site_id = config_paiement["cinetpay_site_id"]
    wave_business_link = config_paiement["wave_business_url"]

    evenements = (
        db.query(Evenement)
        .filter(Evenement.statut == "planifie")
        .order_by(Evenement.date_debut.asc())
        .all()
    )

    cotisation_validee = None
    if succes_id:
        cotisation_validee = db.query(Cotisation).filter(Cotisation.id == succes_id).first()

    # Si retour depuis CinetPay avec txn_id, on vérifie immédiatement le statut
    if not cotisation_validee and txn_id:
        txn = db.query(TransactionPaiement).filter(TransactionPaiement.transaction_id == txn_id).first()
        if txn:
            if txn.statut == "PAYE" and txn.cotisation_id:
                cotisation_validee = db.query(Cotisation).filter(Cotisation.id == txn.cotisation_id).first()
            elif cinetpay_api_key and cinetpay_site_id:
                try:
                    data = _verifier_statut_cinetpay(
                        txn.transaction_id,
                        cinetpay_api_key,
                        cinetpay_site_id,
                    )
                    if data.get("code") == "00" and data.get("data", {}).get("status") == "ACCEPTED":
                        op = data.get("data", {}).get("payment_method") or "Mobile Money"
                        cotisation_validee = _finaliser_transaction_payee(db, txn, operateur=op)
                    else:
                        erreur = "paiement_non_valide"
                except httpx.HTTPError as exc:
                    logger.warning("Echec verification CinetPay %s: %s", txn.transaction_id, exc)
                    erreur = "verification_impossible"
                except (TypeError, ValueError, KeyError) as exc:
                    logger.warning("Reponse CinetPay invalide %s: %s", txn.transaction_id, exc)
                    erreur = "verification_impossible"

    return templates.TemplateResponse(
        request,
        "paiement_en_ligne.html",
        {
            "evenements": evenements,
            "erreur": erreur,
            "cotisation_validee": cotisation_validee,
            "mois_courant": date.today().strftime("%Y-%m"),
            "wave_actif": bool(wave_business_link),
            "cinetpay_actif": bool(cinetpay_api_key and cinetpay_site_id),
        },
    )


@router.post("/initier")
def initier_paiement_en_ligne(
    matricule: str = Form(...),
    type_cotisation: str = Form("Mensuelle"),
    periode: Optional[str] = Form(None),
    evenement_id: Optional[str] = Form(None),
    montant: int = Form(...),
    passerelle: str = Form("CinetPay"),  # "CinetPay" ou "WaveBusiness"
    db: Session = Depends(get_db),
):
    config_paiement = get_config_paiement(db)
    cinetpay_api_key = config_paiement["cinetpay_api_key"]
    cinetpay_site_id = config_paiement["cinetpay_site_id"]
    wave_business_link = config_paiement["wave_business_url"]

    passerelle_clean = passerelle.strip()
    if passerelle_clean == "WaveBusiness" and not wave_business_link:
        return RedirectResponse(url="/paiement?erreur=config_wave", status_code=303)
    if passerelle_clean != "WaveBusiness" and not (cinetpay_api_key and cinetpay_site_id):
        return RedirectResponse(url="/paiement?erreur=config_cinetpay", status_code=303)

    matricule_clean = (matricule or "").strip().upper()
    membre = (
        db.query(Membre)
        .filter(Membre.matricule == matricule_clean, Membre.statut == "Actif")
        .first()
    )
    if not membre:
        return RedirectResponse(url="/paiement?erreur=matricule", status_code=303)

    if montant is None or int(montant) < 500:
        return RedirectResponse(url="/paiement?erreur=montant", status_code=303)

    # CinetPay impose un montant multiple de 5 FCFA
    montant_val = int(montant)
    type_clean = type_cotisation if type_cotisation in TYPES_AUTORISES else "Mensuelle"
    ev_id = int(evenement_id) if evenement_id and str(evenement_id).isdigit() else None
    periode_val = periode.strip() if periode and periode.strip() else date.today().strftime("%Y-%m")

    txn_code = f"PAY-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    txn = TransactionPaiement(
        transaction_id=txn_code,
        membre_id=membre.id,
        evenement_id=ev_id,
        type_cotisation=type_clean,
        periode=periode_val,
        montant=float(montant_val),
        fournisseur=passerelle,
        statut="EN_ATTENTE",
    )
    db.add(txn)
    db.commit()

    # OPTION A : Lien direct Wave Business pré-rempli avec le montant
    if passerelle_clean == "WaveBusiness":
        url_wave = f"{wave_business_link.rstrip('/')}?amount={montant_val}"
        return RedirectResponse(url=url_wave, status_code=303)

    # OPTION B : Checkout automatique CinetPay (Wave, Orange Money, MTN MoMo, Carte)
    if not (cinetpay_api_key and cinetpay_site_id):
        return RedirectResponse(url="/paiement?erreur=config_cinetpay", status_code=303)

    payload = {
        "apikey": cinetpay_api_key,
        "site_id": cinetpay_site_id,
        "transaction_id": txn_code,
        "amount": montant_val,
        "currency": "XOF",
        "description": f"{type_clean} {membre.matricule} ({periode_val})",
        "notify_url": f"{APP_BASE_URL}/paiement/webhook/cinetpay",
        "return_url": f"{APP_BASE_URL}/paiement?txn_id={txn_code}",
        "channels": "ALL",
        "customer_name": membre.nom,
        "customer_surname": membre.prenoms,
        "customer_email": membre.email or "membre@mutuelle.ci",
        "customer_phone_number": membre.telephone or "0700000000",
        "customer_address": membre.localite or "Abidjan",
        "customer_city": membre.localite or "Abidjan",
        "customer_country": "CI",
        "customer_state": "CI",
        "customer_zip_code": "00225",
    }

    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post("https://api-checkout.cinetpay.com/v2/payment", json=payload)
            res_json = resp.json()
    except httpx.HTTPError as exc:
        logger.warning("Impossible d'interroger CinetPay pour %s: %s", txn_code, exc)
        return RedirectResponse(url="/paiement?erreur=connexion_passerelle", status_code=303)

    payment_url = res_json.get("data", {}).get("payment_url")
    if res_json.get("code") == "201" and payment_url:
        return RedirectResponse(url=payment_url, status_code=303)

    return RedirectResponse(url="/paiement?erreur=init_cinetpay", status_code=303)


@router.post("/webhook/cinetpay")
async def webhook_cinetpay(request: Request, db: Session = Depends(get_db)):
    """Notification serveur-à-serveur envoyée automatiquement par CinetPay après paiement."""
    try:
        body = await request.json()
    except Exception:
        form = await request.form()
        body = dict(form)

    txn_id = (body.get("cpm_trans_id") or body.get("transaction_id") or "").strip()
    if not txn_id:
        return JSONResponse({"status": "ignored"}, status_code=200)

    txn = db.query(TransactionPaiement).filter(TransactionPaiement.transaction_id == txn_id).first()
    if not txn:
        return JSONResponse({"status": "not_found"}, status_code=200)

    if txn.statut == "PAYE":
        return JSONResponse({"status": "already_processed"}, status_code=200)

    config_paiement = get_config_paiement(db)
    try:
        data = _verifier_statut_cinetpay(
            txn_id,
            config_paiement["cinetpay_api_key"],
            config_paiement["cinetpay_site_id"],
        )
        if data.get("code") == "00" and data.get("data", {}).get("status") == "ACCEPTED":
            op = data.get("data", {}).get("payment_method") or "Mobile Money"
            _finaliser_transaction_payee(db, txn, operateur=op)
            return JSONResponse({"status": "ok"}, status_code=200)
    except (httpx.HTTPError, TypeError, ValueError, KeyError) as exc:
        logger.warning("Verification webhook CinetPay impossible pour %s: %s", txn_id, exc)

    return JSONResponse({"status": "pending"}, status_code=200)


@router.get("/recu/{cotisation_id}", response_class=HTMLResponse)
def recu_paiement_public(
    cotisation_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    cotisation = db.query(Cotisation).filter(Cotisation.id == cotisation_id).first()
    if not cotisation:
        raise HTTPException(status_code=404, detail="Reçu introuvable")

    return templates.TemplateResponse(
        request,
        "recu_cotisation.html",
        {"cotisation": cotisation, "utilisateur": None},
    )