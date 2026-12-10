import csv
import io
from datetime import date, datetime
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from auth_utils import exiger_roles
from config_utils import enregistrer_action
from database import get_db
from models import Cotisation, Evenement, Membre, Utilisateur

try:
    from routers.caisse import supprimer_cotisation_caisse, synchroniser_cotisation_caisse
except ModuleNotFoundError:
    from caisse import supprimer_cotisation_caisse, synchroniser_cotisation_caisse


router = APIRouter(prefix="/cotisations", tags=["Cotisations"])
from pathlib import Path
from fastapi.responses import Response
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _parser_date(valeur: Optional[str], defaut: date) -> date:
    if not valeur:
        return defaut
    try:
        return datetime.strptime(valeur.strip(), "%Y-%m-%d").date()
    except ValueError:
        return defaut


def _parser_evenement_id(valeur: Optional[str]) -> Optional[int]:
    if not valeur:
        return None
    val = str(valeur).strip()
    if not val.isdigit():
        return None
    return int(val)


def generer_reference(db: Session, date_paiement: date) -> str:
    prefixe = f"COT-{date_paiement.strftime('%Y%m')}"
    dernier = db.query(Cotisation).order_by(Cotisation.id.desc()).first()
    numero = (dernier.id + 1) if dernier else 1
    ref = f"{prefixe}-{numero:04d}"
    while db.query(Cotisation).filter(Cotisation.reference == ref).first() is not None:
        numero += 1
        ref = f"{prefixe}-{numero:04d}"
    return ref


@router.get("/", response_class=HTMLResponse)
def liste_cotisations(
    request: Request,
    q: Optional[str] = "",
    periode: Optional[str] = "",
    type_cotisation: Optional[str] = "",
    erreur: Optional[str] = None,
    succes: Optional[str] = None,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    query = (
        db.query(Cotisation)
        .join(Membre)
        .options(joinedload(Cotisation.membre), joinedload(Cotisation.evenement))
    )

    if q:
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Cotisation.reference.ilike(search),
                Cotisation.observation.ilike(search),
                Membre.matricule.ilike(search),
                Membre.nom.ilike(search),
                Membre.prenoms.ilike(search),
                Membre.telephone.ilike(search),
            )
        )

    if periode:
        query = query.filter(Cotisation.periode == periode.strip())

    if type_cotisation:
        query = query.filter(Cotisation.type_cotisation == type_cotisation)

    cotisations = query.order_by(Cotisation.id.desc()).all()
    membres = (
        db.query(Membre)
        .filter(Membre.statut == "Actif")
        .order_by(Membre.nom.asc(), Membre.prenoms.asc())
        .all()
    )
    evenements = db.query(Evenement).order_by(Evenement.date_debut.desc()).all()

    total_encaisse = sum(c.montant for c in cotisations)
    mois_courant = date.today().strftime("%Y-%m")
    total_mois = sum(
        c.montant
        for c in db.query(Cotisation).filter(Cotisation.periode == mois_courant).all()
    )

    stats = {
        "nb_paiements": len(cotisations),
        "total_encaisse": total_encaisse,
        "total_mois": total_mois,
        "mois_courant": mois_courant,
    }

    return templates.TemplateResponse(
        request,
        "cotisations.html",
        {
            "utilisateur": utilisateur,
            "cotisations": cotisations,
            "membres": membres,
            "evenements": evenements,
            "stats": stats,
            "q": q or "",
            "periode": periode or "",
            "type_cotisation": type_cotisation or "",
            "erreur": erreur,
            "succes": succes,
            "today": date.today().isoformat(),
        },
    )


@router.get("/export-csv")
def exporter_cotisations_csv(
    q: Optional[str] = "",
    periode: Optional[str] = "",
    type_cotisation: Optional[str] = "",
    db: Session = Depends(get_db),
    _: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    query = db.query(Cotisation).join(Membre)

    if q:
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Cotisation.reference.ilike(search),
                Cotisation.observation.ilike(search),
                Membre.matricule.ilike(search),
                Membre.nom.ilike(search),
                Membre.prenoms.ilike(search),
                Membre.telephone.ilike(search),
            )
        )

    if periode:
        query = query.filter(Cotisation.periode == periode.strip())

    if type_cotisation:
        query = query.filter(Cotisation.type_cotisation == type_cotisation)

    cotisations = query.order_by(Cotisation.id.desc()).all()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Reference",
            "Matricule",
            "Adherent",
            "Telephone",
            "Type",
            "Periode",
            "Montant (FCFA)",
            "Mode de paiement",
            "Observation",
            "Date de paiement",
        ]
    )

    for c in cotisations:
        writer.writerow(
            [
                c.reference,
                c.membre.matricule,
                c.membre.nom_complet,
                c.membre.telephone,
                c.type_cotisation,
                c.periode or "",
                f"{c.montant:.0f}",
                c.mode_paiement,
                c.observation or "",
                c.date_paiement.isoformat() if c.date_paiement else "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="cotisations.csv"'},
    )


@router.post("/ajouter")
def ajouter_cotisation(
    request: Request,
    membre_id: int = Form(...),
    evenement_id: Optional[str] = Form(None),
    type_cotisation: str = Form("Mensuelle"),
    periode: Optional[str] = Form(None),
    montant: float = Form(...),
    mode_paiement: str = Form("Espèces"),
    date_paiement: Optional[str] = Form(None),
    observation: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    if membre.statut != "Actif":
        return RedirectResponse(url="/cotisations?erreur=statut", status_code=303)

    if montant <= 0:
        return RedirectResponse(url="/cotisations?erreur=montant", status_code=303)

    ev_id = _parser_evenement_id(evenement_id)
    if ev_id is not None and db.query(Evenement).filter(Evenement.id == ev_id).first() is None:
        ev_id = None

    date_paie = _parser_date(date_paiement, date.today())
    periode_val = (
        periode.strip()
        if periode and periode.strip()
        else date_paie.strftime("%Y-%m")
    )

    nouvelle = Cotisation(
        reference=generer_reference(db, date_paie),
        membre_id=membre.id,
        evenement_id=ev_id,
        type_cotisation=type_cotisation,
        periode=periode_val,
        montant=float(montant),
        mode_paiement=mode_paiement,
        date_paiement=date_paie,
        observation=observation.strip() if observation else "",
    )
    db.add(nouvelle)
    db.flush()
    db.refresh(nouvelle)
    synchroniser_cotisation_caisse(db, nouvelle, utilisateur_id=utilisateur.id if utilisateur else None)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Cotisations",
        action="Encaissement",
        details=(
            f"Cotisation {nouvelle.reference} ({nouvelle.type_cotisation}, période {nouvelle.periode}) "
            f"de {nouvelle.montant:,.0f} FCFA ({nouvelle.mode_paiement}) pour {membre.nom_complet} ({membre.matricule})"
        ),
        request=request,
    )
    return RedirectResponse(url="/cotisations?succes=ajoute", status_code=303)


@router.post("/modifier/{cotisation_id}")
def modifier_cotisation(
    request: Request,
    cotisation_id: int,
    membre_id: int = Form(...),
    evenement_id: Optional[str] = Form(None),
    type_cotisation: str = Form("Mensuelle"),
    periode: Optional[str] = Form(None),
    montant: float = Form(...),
    mode_paiement: str = Form("Espèces"),
    date_paiement: Optional[str] = Form(None),
    observation: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    cotisation = db.query(Cotisation).filter(Cotisation.id == cotisation_id).first()
    if not cotisation:
        raise HTTPException(status_code=404, detail="Cotisation introuvable")

    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    if montant <= 0:
        return RedirectResponse(url="/cotisations?erreur=montant", status_code=303)

    ev_id = _parser_evenement_id(evenement_id)
    if ev_id is not None and db.query(Evenement).filter(Evenement.id == ev_id).first() is None:
        ev_id = None

    date_paie = _parser_date(date_paiement, cotisation.date_paiement)
    periode_val = (
        periode.strip()
        if periode and periode.strip()
        else date_paie.strftime("%Y-%m")
    )

    cotisation.membre_id = membre.id
    cotisation.evenement_id = ev_id
    cotisation.type_cotisation = type_cotisation
    cotisation.periode = periode_val
    cotisation.montant = float(montant)
    cotisation.mode_paiement = mode_paiement
    cotisation.date_paiement = date_paie
    cotisation.observation = observation.strip() if observation else ""

    db.flush()
    db.refresh(cotisation)
    synchroniser_cotisation_caisse(db, cotisation, utilisateur_id=utilisateur.id if utilisateur else None)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Cotisations",
        action="Modification cotisation",
        details=(
            f"Modification de {cotisation.reference} : {cotisation.montant:,.0f} FCFA "
            f"({cotisation.mode_paiement}, période {cotisation.periode}) pour {membre.nom_complet}"
        ),
        request=request,
    )
    return RedirectResponse(url="/cotisations?succes=modifie", status_code=303)


@router.post("/supprimer/{cotisation_id}")
def supprimer_cotisation(
    request: Request,
    cotisation_id: int,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    cotisation = db.query(Cotisation).filter(Cotisation.id == cotisation_id).first()
    if not cotisation:
        raise HTTPException(status_code=404, detail="Cotisation introuvable")

    ref_supprimee = cotisation.reference
    montant_supprime = cotisation.montant
    nom_membre = cotisation.membre.nom_complet if cotisation.membre else f"ID #{cotisation.membre_id}"

    supprimer_cotisation_caisse(db, cotisation.id)
    db.delete(cotisation)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Cotisations",
        action="Suppression cotisation",
        details=f"Suppression de {ref_supprimee} ({montant_supprime:,.0f} FCFA) de {nom_membre}",
        request=request,
    )
    return RedirectResponse(url="/cotisations?succes=supprime", status_code=303)


@router.get("/recu/{cotisation_id}", response_class=HTMLResponse)
def voir_recu(
    cotisation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    cotisation = db.query(Cotisation).filter(Cotisation.id == cotisation_id).first()
    if not cotisation:
        raise HTTPException(status_code=404, detail="Reçu introuvable")

    return templates.TemplateResponse(
        request,
        "recu_cotisation.html",
        {"cotisation": cotisation, "utilisateur": utilisateur},
    )



@router.get("/recu/{cotisation_id}/pdf")
def telecharger_recu_pdf(
    cotisation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    cotisation = (
        db.query(Cotisation)
        .options(joinedload(Cotisation.membre))
        .filter(Cotisation.id == cotisation_id)
        .first()
    )
    if not cotisation:
        raise HTTPException(status_code=404, detail="Reçu introuvable")

    return templates.TemplateResponse(
        request,
        "recu_cotisation.html",
        {"cotisation": cotisation, "utilisateur": utilisateur},
        headers={
            "Content-Disposition": f'inline; filename="recu_{cotisation.reference}.html"',
        },
    )