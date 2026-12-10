from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from auth_utils import exiger_connexion
from database import get_db
from models import (
    Cotisation,
    DepenseEvenement,
    Evenement,
    Membre,
    ParticipationEvenement,
    Prestation,
    Utilisateur,
)

try:
    from routers.caisse import (
        supprimer_depense_evenement_caisse,
        synchroniser_depense_evenement_caisse,
    )
except ModuleNotFoundError:
    from caisse import (
        supprimer_depense_evenement_caisse,
        synchroniser_depense_evenement_caisse,
    )


router = APIRouter(prefix="/evenements", tags=["Événements"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

ROLES_ECRITURE_EVENEMENT = {"admin", "secretaire"}
ROLES_FINANCE_EVENEMENT = {"admin", "tresorier", "secretaire"}
STATUTS_EVENEMENT = {"planifie", "termine", "annule"}
STATUTS_PRESENCE = {"confirme", "present", "absent"}


def role_courant(utilisateur: Utilisateur | None) -> str:
    if not utilisateur or not getattr(utilisateur, "role", None):
        return ""
    return utilisateur.role.strip().lower()


def calculer_bilan_evenement(ev: Evenement, db: Session) -> dict:
    """Calcule le bilan financier d'un événement sans fausser la caisse globale."""
    depenses_organisation = sum((d.montant_fcfa or 0) for d in (ev.depenses or []))

    prestations_liees = 0.0
    if hasattr(Prestation, "evenement_id"):
        prestations_liees = float(
            db.query(func.coalesce(func.sum(Prestation.montant_alloue), 0))
            .filter(Prestation.evenement_id == ev.id)
            .scalar()
            or 0
        )

    entrees_liees = 0.0
    if hasattr(Cotisation, "evenement_id"):
        entrees_liees = float(
            db.query(func.coalesce(func.sum(Cotisation.montant), 0))
            .filter(Cotisation.evenement_id == ev.id)
            .scalar()
            or 0
        )

    total_sorties = float(depenses_organisation) + prestations_liees
    ecart_budget = float(ev.budget_fcfa or 0) - total_sorties
    solde_net_evenement = entrees_liees - total_sorties

    return {
        "budget_prevu": float(ev.budget_fcfa or 0),
        "entrees_liees": entrees_liees,
        "depenses_organisation": float(depenses_organisation),
        "depenses_reelles": float(depenses_organisation),
        "prestations_liees": prestations_liees,
        "total_sorties": total_sorties,
        "ecart_budget": ecart_budget,
        "solde_net_evenement": solde_net_evenement,
    }


@router.get("", response_class=HTMLResponse)
def liste_evenements(
    request: Request,
    q: str = "",
    categorie: str = "",
    statut: str = "",
    tri: str = "date_desc",
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    tous_evenements = (
        db.query(Evenement)
        .options(joinedload(Evenement.participations), joinedload(Evenement.depenses))
        .all()
    )

    now = datetime.utcnow()
    a_venir = sum(1 for e in tous_evenements if e.date_debut >= now and e.statut == "planifie")
    termines = sum(1 for e in tous_evenements if e.statut == "termine")
    budget_total = db.query(func.coalesce(func.sum(Evenement.budget_fcfa), 0)).scalar()

    query = (
        db.query(Evenement)
        .options(joinedload(Evenement.participations), joinedload(Evenement.depenses))
    )

    terme = (q or "").strip().lower()
    if terme:
        query = query.filter(
            Evenement.titre.ilike(f"%{terme}%")
            | Evenement.lieu.ilike(f"%{terme}%")
            | Evenement.description.ilike(f"%{terme}%")
        )

    if categorie:
        query = query.filter(Evenement.categorie == categorie)

    if statut:
        query = query.filter(Evenement.statut == statut)

    ordres = {
        "date_desc": Evenement.date_debut.desc(),
        "date_asc": Evenement.date_debut.asc(),
        "budget_desc": Evenement.budget_fcfa.desc(),
        "budget_asc": Evenement.budget_fcfa.asc(),
    }
    evenements = query.order_by(ordres.get(tri, Evenement.date_debut.desc())).all()

    return templates.TemplateResponse(
        request=request,
        name="evenements.html",
        context={
            "utilisateur": utilisateur,
            "evenements": evenements,
            "q": q,
            "categorie": categorie,
            "statut": statut,
            "tri": tri,
            "stats": {
                "a_venir": a_venir,
                "termines": termines,
                "budget_total": int(budget_total or 0),
            },
        },
    )


@router.post("/ajouter")
def ajouter_evenement(
    request: Request,
    titre: str = Form(...),
    categorie: str = Form("assemblee"),
    date_debut: str = Form(...),
    lieu: str = Form(""),
    budget_fcfa: int = Form(0),
    description: str = Form(""),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_ECRITURE_EVENEMENT:
        return RedirectResponse("/evenements?erreur=role", status_code=303)

    if budget_fcfa < 0:
        return RedirectResponse("/evenements?erreur=montant", status_code=303)

    dt_debut = datetime.fromisoformat(date_debut)
    ev = Evenement(
        titre=titre.strip(),
        categorie=categorie,
        date_debut=dt_debut,
        lieu=lieu.strip() or None,
        budget_fcfa=budget_fcfa,
        description=description.strip() or None,
        statut="planifie",
        createur_id=utilisateur.id,
    )
    db.add(ev)
    db.commit()
    return RedirectResponse("/evenements?succes=ajoute", status_code=303)


@router.post("/{evenement_id}/supprimer")
def supprimer_evenement(
    evenement_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_ECRITURE_EVENEMENT:
        return RedirectResponse("/evenements?erreur=role", status_code=303)

    ev = db.query(Evenement).filter(Evenement.id == evenement_id).first()
    if ev:
        if ev.depenses or ev.participations:
            return RedirectResponse("/evenements?erreur=historique", status_code=303)
        db.delete(ev)
        db.commit()
    return RedirectResponse("/evenements?succes=supprime", status_code=303)


@router.post("/{evenement_id}/statut")
def changer_statut_evenement(
    evenement_id: int,
    request: Request,
    statut: str = Form(...),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_FINANCE_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    if statut not in STATUTS_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=statut", status_code=303)

    ev = db.query(Evenement).filter(Evenement.id == evenement_id).first()
    if not ev:
        return RedirectResponse("/evenements?erreur=introuvable", status_code=303)

    ev.statut = statut
    db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=modifie", status_code=303)


@router.get("/{evenement_id}/bilan", response_class=HTMLResponse)
def detail_bilan_evenement(
    evenement_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    ev = (
        db.query(Evenement)
        .options(
            joinedload(Evenement.depenses),
            joinedload(Evenement.participations).joinedload(ParticipationEvenement.membre),
        )
        .filter(Evenement.id == evenement_id)
        .first()
    )
    if not ev:
        return RedirectResponse("/evenements?erreur=introuvable", status_code=303)

    bilan = calculer_bilan_evenement(ev, db)
    depenses = sorted(ev.depenses, key=lambda d: d.date_depense, reverse=True)
    participations = sorted(
        ev.participations,
        key=lambda p: (p.membre.nom.lower() if p.membre and p.membre.nom else ""),
    )
    membres_inscrits_ids = {p.membre_id for p in ev.participations}
    membres_disponibles = (
        db.query(Membre)
        .filter(Membre.statut == "Actif")
        .order_by(Membre.nom.asc(), Membre.prenoms.asc())
        .all()
    )
    membres_a_inscrire = [m for m in membres_disponibles if m.id not in membres_inscrits_ids]

    return templates.TemplateResponse(
        request=request,
        name="evenement_bilan.html",
        context={
            "utilisateur": utilisateur,
            "evenement": ev,
            "depenses": depenses,
            "bilan": bilan,
            "participations": participations,
            "membres_a_inscrire": membres_a_inscrire,
        },
    )


@router.post("/{evenement_id}/participations/ajouter")
def inscrire_membre_evenement(
    evenement_id: int,
    request: Request,
    membre_id: int = Form(...),
    statut_presence: str = Form("confirme"),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_FINANCE_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    ev = db.query(Evenement).filter(Evenement.id == evenement_id).first()
    if not ev:
        return RedirectResponse("/evenements?erreur=introuvable", status_code=303)

    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=introuvable", status_code=303)

    if statut_presence not in STATUTS_PRESENCE:
        statut_presence = "confirme"

    existante = (
        db.query(ParticipationEvenement)
        .filter(
            ParticipationEvenement.evenement_id == evenement_id,
            ParticipationEvenement.membre_id == membre_id,
        )
        .first()
    )
    if existante:
        existante.statut_presence = statut_presence
    else:
        db.add(
            ParticipationEvenement(
                evenement_id=evenement_id,
                membre_id=membre_id,
                statut_presence=statut_presence,
            )
        )
    db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=ajoute", status_code=303)


@router.post("/{evenement_id}/participations/{participation_id}/presence")
def modifier_presence_membre(
    evenement_id: int,
    participation_id: int,
    request: Request,
    statut_presence: str = Form(...),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_FINANCE_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    if statut_presence not in STATUTS_PRESENCE:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=statut", status_code=303)

    part = (
        db.query(ParticipationEvenement)
        .filter(
            ParticipationEvenement.id == participation_id,
            ParticipationEvenement.evenement_id == evenement_id,
        )
        .first()
    )
    if part:
        part.statut_presence = statut_presence
        db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=modifie", status_code=303)


@router.post("/{evenement_id}/participations/{participation_id}/retirer")
def retirer_membre_evenement(
    evenement_id: int,
    participation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_ECRITURE_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    part = (
        db.query(ParticipationEvenement)
        .filter(
            ParticipationEvenement.id == participation_id,
            ParticipationEvenement.evenement_id == evenement_id,
        )
        .first()
    )
    if part:
        db.delete(part)
        db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=supprime", status_code=303)


@router.post("/{evenement_id}/depenses/ajouter")
def ajouter_depense_evenement(
    evenement_id: int,
    request: Request,
    libelle: str = Form(...),
    montant_fcfa: int = Form(...),
    date_depense: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in ROLES_FINANCE_EVENEMENT:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    ev = db.query(Evenement).filter(Evenement.id == evenement_id).first()
    if not ev:
        return RedirectResponse("/evenements?erreur=introuvable", status_code=303)

    if montant_fcfa <= 0:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=montant", status_code=303)

    dt_depense = datetime.fromisoformat(date_depense) if date_depense else datetime.utcnow()

    depense = DepenseEvenement(
        evenement_id=ev.id,
        libelle=libelle.strip(),
        montant_fcfa=montant_fcfa,
        date_depense=dt_depense,
        notes=notes.strip() or None,
    )
    db.add(depense)
    db.flush()
    db.refresh(depense)
    synchroniser_depense_evenement_caisse(
        db,
        depense,
        titre_evenement=ev.titre,
        utilisateur_id=utilisateur.id,
    )
    db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=ajoute", status_code=303)


@router.post("/{evenement_id}/depenses/{depense_id}/supprimer")
def supprimer_depense_evenement(
    evenement_id: int,
    depense_id: int,
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if role_courant(utilisateur) not in {"admin", "tresorier"}:
        return RedirectResponse(f"/evenements/{evenement_id}/bilan?erreur=role", status_code=303)

    depense = (
        db.query(DepenseEvenement)
        .filter(DepenseEvenement.id == depense_id, DepenseEvenement.evenement_id == evenement_id)
        .first()
    )
    if depense:
        supprimer_depense_evenement_caisse(db, depense.id)
        db.delete(depense)
        db.commit()
    return RedirectResponse(f"/evenements/{evenement_id}/bilan?succes=supprime", status_code=303)