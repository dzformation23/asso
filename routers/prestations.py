from datetime import date, datetime
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth_utils import exiger_roles
from config_utils import enregistrer_action
from database import get_db
from models import Membre, Prestation, Utilisateur

try:
    from routers.caisse import supprimer_prestation_caisse, synchroniser_prestation_caisse
except ModuleNotFoundError:
    from caisse import supprimer_prestation_caisse, synchroniser_prestation_caisse


router = APIRouter(prefix="/prestations", tags=["Prestations"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

STATUTS_VALIDES = {"En attente", "Validée", "Versée"}


def generer_reference_prestation(db: Session, date_demande: date) -> str:
    prefixe = f"PRE-{date_demande.strftime('%Y%m')}"
    dernier = db.query(Prestation).order_by(Prestation.id.desc()).first()
    numero = (dernier.id + 1) if dernier else 1
    ref = f"{prefixe}-{numero:04d}"
    while db.query(Prestation).filter(Prestation.reference == ref).first() is not None:
        numero += 1
        ref = f"{prefixe}-{numero:04d}"
    return ref


@router.get("/", response_class=HTMLResponse)
def liste_prestations(
    request: Request,
    q: Optional[str] = "",
    statut: Optional[str] = "",
    type_evenement: Optional[str] = "",
    erreur: Optional[str] = None,
    succes: Optional[str] = None,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    query = db.query(Prestation).join(Membre)

    if q:
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Prestation.reference.ilike(search),
                Prestation.type_evenement.ilike(search),
                Prestation.description.ilike(search),
                Membre.matricule.ilike(search),
                Membre.nom.ilike(search),
                Membre.prenoms.ilike(search),
                Membre.telephone.ilike(search),
            )
        )

    if statut:
        query = query.filter(Prestation.statut == statut)

    if type_evenement:
        query = query.filter(Prestation.type_evenement == type_evenement)

    prestations = query.order_by(Prestation.id.desc()).all()
    membres = (
        db.query(Membre)
        .filter(Membre.statut != "Radié")
        .order_by(Membre.nom.asc(), Membre.prenoms.asc())
        .all()
    )

    total_alloue = sum(p.montant_alloue for p in prestations)
    total_verse = sum(p.montant_alloue for p in prestations if p.statut == "Versée")
    nb_en_attente = sum(1 for p in prestations if p.statut == "En attente")

    stats = {
        "total_alloue": total_alloue,
        "total_verse": total_verse,
        "nb_en_attente": nb_en_attente,
        "nb_total": len(prestations),
    }

    return templates.TemplateResponse(
        request,
        "prestations.html",
        {
            "utilisateur": utilisateur,
            "prestations": prestations,
            "membres": membres,
            "stats": stats,
            "q": q or "",
            "statut": statut or "",
            "type_evenement": type_evenement or "",
            "erreur": erreur,
            "succes": succes,
            "today": date.today().isoformat(),
        },
    )


@router.post("/ajouter")
def ajouter_prestation(
    request: Request,
    membre_id: int = Form(...),
    type_evenement: str = Form(...),
    montant_alloue: float = Form(...),
    statut: str = Form("Validée"),
    date_demande: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    if montant_alloue <= 0:
        return RedirectResponse(url="/prestations?erreur=montant", status_code=303)

    statut_propre = statut if statut in STATUTS_VALIDES else "Validée"
    date_dem = (
        datetime.strptime(date_demande, "%Y-%m-%d").date()
        if date_demande
        else date.today()
    )

    nouvelle = Prestation(
        reference=generer_reference_prestation(db, date_dem),
        membre_id=membre.id,
        type_evenement=type_evenement.strip(),
        montant_alloue=float(montant_alloue),
        statut=statut_propre,
        date_demande=date_dem,
        description=description.strip() if description else "",
    )
    db.add(nouvelle)
    db.flush()
    db.refresh(nouvelle)
    synchroniser_prestation_caisse(db, nouvelle, utilisateur_id=utilisateur.id if utilisateur else None)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Prestations",
        action="Création prestation",
        details=(
            f"Prestation {nouvelle.reference} ({nouvelle.type_evenement}) de "
            f"{nouvelle.montant_alloue:,.0f} FCFA [Statut : {nouvelle.statut}] "
            f"pour {membre.nom_complet} ({membre.matricule})"
        ),
        request=request,
    )
    return RedirectResponse(url="/prestations?succes=ajoute", status_code=303)


@router.post("/modifier/{prestation_id}")
def modifier_prestation(
    request: Request,
    prestation_id: int,
    membre_id: int = Form(...),
    type_evenement: str = Form(...),
    montant_alloue: float = Form(...),
    statut: str = Form("Validée"),
    date_demande: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    prestation = db.query(Prestation).filter(Prestation.id == prestation_id).first()
    if not prestation:
        raise HTTPException(status_code=404, detail="Prestation introuvable")

    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    if montant_alloue <= 0:
        return RedirectResponse(url="/prestations?erreur=montant", status_code=303)

    prestation.membre_id = membre.id
    prestation.type_evenement = type_evenement.strip()
    prestation.montant_alloue = float(montant_alloue)
    if statut in STATUTS_VALIDES:
        prestation.statut = statut
    if date_demande:
        prestation.date_demande = datetime.strptime(date_demande, "%Y-%m-%d").date()
    prestation.description = description.strip() if description else ""

    db.flush()
    db.refresh(prestation)
    synchroniser_prestation_caisse(db, prestation, utilisateur_id=utilisateur.id if utilisateur else None)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Prestations",
        action="Modification prestation",
        details=(
            f"Mise à jour de {prestation.reference} ({prestation.type_evenement}) : "
            f"{prestation.montant_alloue:,.0f} FCFA [Statut : {prestation.statut}] "
            f"pour {membre.nom_complet}"
        ),
        request=request,
    )
    return RedirectResponse(url="/prestations?succes=modifie", status_code=303)


@router.post("/statut/{prestation_id}")
def changer_statut_prestation(
    request: Request,
    prestation_id: int,
    statut: str = Form(...),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    prestation = db.query(Prestation).filter(Prestation.id == prestation_id).first()
    if not prestation:
        raise HTTPException(status_code=404, detail="Prestation introuvable")

    ancien_statut = prestation.statut
    if statut in STATUTS_VALIDES:
        prestation.statut = statut
        db.flush()
        db.refresh(prestation)
        synchroniser_prestation_caisse(db, prestation, utilisateur_id=utilisateur.id if utilisateur else None)
        db.commit()

        nom_membre = prestation.membre.nom_complet if prestation.membre else f"ID #{prestation.membre_id}"
        enregistrer_action(
            db=db,
            utilisateur=utilisateur,
            module="Prestations",
            action="Changement statut",
            details=(
                f"Prestation {prestation.reference} ({nom_membre}, {prestation.montant_alloue:,.0f} FCFA) "
                f"passée de '{ancien_statut}' à '{statut}'"
            ),
            request=request,
        )

    return RedirectResponse(url="/prestations?succes=modifie", status_code=303)


@router.post("/supprimer/{prestation_id}")
def supprimer_prestation(
    request: Request,
    prestation_id: int,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    prestation = db.query(Prestation).filter(Prestation.id == prestation_id).first()
    if not prestation:
        raise HTTPException(status_code=404, detail="Prestation introuvable")

    ref_supprimee = prestation.reference
    type_ev = prestation.type_evenement
    montant_supprime = prestation.montant_alloue
    nom_membre = prestation.membre.nom_complet if prestation.membre else f"ID #{prestation.membre_id}"

    supprimer_prestation_caisse(db, prestation.id)
    db.delete(prestation)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Prestations",
        action="Suppression prestation",
        details=f"Suppression de {ref_supprimee} ({type_ev} — {montant_supprime:,.0f} FCFA) de {nom_membre}",
        request=request,
    )
    return RedirectResponse(url="/prestations?succes=supprime", status_code=303)