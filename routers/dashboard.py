from datetime import date
from collections import defaultdict
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from sqlalchemy.orm import Session

from auth_utils import exiger_roles
from database import get_db
from models import (
    Cotisation,
    Evenement,
    Membre,
    MouvementCaisse,
    Prestation,
    Utilisateur,
)

router = APIRouter(prefix="/dashboard", tags=["Tableau de bord"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@router.get("/", response_class=HTMLResponse)
def tableau_de_bord(
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur | None = Depends(
        exiger_roles("admin", "tresorier", "secretaire", "lecteur")
    ),
):
    if not utilisateur:
        return RedirectResponse(url="/connexion", status_code=303)

    cotisations = db.query(Cotisation).order_by(Cotisation.id.desc()).all()
    prestations = db.query(Prestation).order_by(Prestation.id.desc()).all()
    membres = db.query(Membre).all()
    evenements = db.query(Evenement).all()
    mouvements = db.query(MouvementCaisse).all()

    mois_courant = date.today().strftime("%Y-%m")

    total_cotisations = sum(c.montant for c in cotisations)
    cotisations_mois = sum(c.montant for c in cotisations if c.periode == mois_courant)

    prestations_versees = sum(p.montant_alloue for p in prestations if p.statut == "Versée")
    prestations_validees = sum(p.montant_alloue for p in prestations if p.statut == "Validée")
    prestations_attente = sum(p.montant_alloue for p in prestations if p.statut == "En attente")

    total_entrees_caisse = sum(
        float(m.montant or 0) for m in mouvements if m.sens == "ENTREE"
    )
    total_sorties_caisse = sum(
        float(m.montant or 0) for m in mouvements if m.sens == "SORTIE"
    )
    solde_caisse = (
        total_entrees_caisse - total_sorties_caisse
        if mouvements
        else total_cotisations - prestations_versees
    )

    # Répartition par mode de paiement
    par_mode = {}
    for c in cotisations:
        mode = c.mode_paiement or "Non précisé"
        par_mode[mode] = par_mode.get(mode, 0.0) + c.montant

    # Répartition par motif de prestation
    par_motif = {}
    for p in prestations:
        motif = p.type_evenement or "Autre"
        par_motif[motif] = par_motif.get(motif, 0.0) + p.montant_alloue

    evolution_labels = []
    evolution_cotisations = []
    evolution_prestations = []
    evolution_entrees = []
    evolution_sorties = []
    evolution_membres = []
    mois_index = defaultdict(lambda: [0.0, 0.0])

    for offset in range(11, -1, -1):
        mois = date.today().month - offset
        annee = date.today().year
        while mois <= 0:
            mois += 12
            annee -= 1
        cle = f"{annee}-{mois:02d}"
        evolution_labels.append(
            date(annee, mois, 1).strftime("%b %Y")
            .replace("Jan", "Jan.")
            .replace("Feb", "Fév.")
            .replace("Mar", "Mars")
            .replace("Apr", "Avr.")
            .replace("May", "Mai")
            .replace("Jun", "Juin")
            .replace("Jul", "Juil.")
            .replace("Aug", "Août")
            .replace("Sep", "Sept.")
            .replace("Oct", "Oct.")
            .replace("Nov", "Nov.")
            .replace("Dec", "Déc.")
        )

        cotisations_mois = sum(
            float(c.montant or 0)
            for c in cotisations
            if c.periode == cle
            or (c.date_paiement and c.date_paiement.strftime("%Y-%m") == cle)
        )
        prestations_mois = sum(
            float(p.montant_alloue or 0)
            for p in prestations
            if p.statut == "Versée"
            and p.date_demande
            and p.date_demande.strftime("%Y-%m") == cle
        )
        entrees_mois = sum(
            float(m.montant or 0)
            for m in mouvements
            if m.sens == "ENTREE"
            and m.date_mouvement
            and m.date_mouvement.strftime("%Y-%m") == cle
        )
        sorties_mois = sum(
            float(m.montant or 0)
            for m in mouvements
            if m.sens == "SORTIE"
            and m.date_mouvement
            and m.date_mouvement.strftime("%Y-%m") == cle
        )
        membres_cumules = sum(
            1 for membre in membres
            if membre.date_adhesion
            and f"{membre.date_adhesion.year}-{membre.date_adhesion.month:02d}" <= cle
        )

        evolution_cotisations.append(cotisations_mois)
        evolution_prestations.append(prestations_mois)
        evolution_entrees.append(entrees_mois)
        evolution_sorties.append(sorties_mois)
        evolution_membres.append(membres_cumules)

    evenements_avenir = sum(
        1 for evenement in evenements
        if evenement.statut == "planifie"
        and evenement.date_debut
        and evenement.date_debut.date() >= date.today()
    )
    evenements_terminees = sum(1 for evenement in evenements if evenement.statut == "termine")
    budget_events = sum(float(e.budget_fcfa or 0) for e in evenements)

    stats = {
        "total_cotisations": total_cotisations,
        "cotisations_mois": cotisations_mois,
        "mois_courant": mois_courant,
        "prestations_versees": prestations_versees,
        "prestations_validees": prestations_validees,
        "prestations_attente": prestations_attente,
        "solde_caisse": solde_caisse,
        "membres_total": len(membres),
        "membres_actifs": sum(1 for m in membres if m.statut == "Actif"),
        "nb_cotisations": len(cotisations),
        "nb_prestations": len(prestations),
        "total_entrees_caisse": total_entrees_caisse,
        "total_sorties_caisse": total_sorties_caisse,
        "membres_suspendus": sum(1 for m in membres if m.statut == "Suspendu"),
        "membres_radies": sum(1 for m in membres if m.statut in ("Radié", "Décédé")),
        "evenements_total": len(evenements),
        "evenements_avenir": evenements_avenir,
        "evenements_terminees": evenements_terminees,
        "budget_events": budget_events,
    }

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "utilisateur": utilisateur,
            "stats": stats,
            "par_mode": sorted(par_mode.items(), key=lambda x: x[1], reverse=True),
            "par_motif": sorted(par_motif.items(), key=lambda x: x[1], reverse=True),
            "dernieres_cotisations": cotisations[:5],
            "dernieres_prestations": prestations[:5],
            "evolution_labels": evolution_labels,
            "evolution_cotisations": evolution_cotisations,
            "evolution_prestations": evolution_prestations,
            "evolution_entrees": evolution_entrees,
            "evolution_sorties": evolution_sorties,
            "evolution_membres": evolution_membres,
        },
    )