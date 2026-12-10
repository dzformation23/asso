import csv
import io
from datetime import date, datetime
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session,joinedload

from auth_utils import exiger_roles
from database import get_db
from models import Cotisation, DepenseEvenement, Evenement, MouvementCaisse, Prestation, Utilisateur


MODES_PAIEMENT_CAISSE = [
    "Espèces",
    "Wave",
    "Orange Money",
    "MTN Mobile Money",
    "Virement",
]

CATEGORIES_ENTREE = [
    "Adhésion",
    "Cotisation mensuelle",
    "Cotisation exceptionnelle",
    "Don / Subvention",
    "Autre entrée",
]

CATEGORIES_SORTIE = [
    "Prestation sociale",
    "Dépense événement",
    "Fonctionnement",
    "Frais divers",
]


def generer_reference_caisse(db: Session, date_mvt: date) -> str:
    prefixe = f"CAI-{date_mvt.strftime('%Y%m')}"
    dernier = db.query(MouvementCaisse).order_by(MouvementCaisse.id.desc()).first()
    numero = (dernier.id + 1) if dernier else 1
    ref = f"{prefixe}-{numero:04d}"
    while db.query(MouvementCaisse).filter(MouvementCaisse.reference == ref).first() is not None:
        numero += 1
        ref = f"{prefixe}-{numero:04d}"
    return ref


def calculer_soldes_caisse(db: Session) -> dict:
    mouvements = db.query(MouvementCaisse).all()
    total_entrees = sum(float(m.montant or 0) for m in mouvements if m.sens == "ENTREE")
    total_sorties = sum(float(m.montant or 0) for m in mouvements if m.sens == "SORTIE")
    solde_global = total_entrees - total_sorties

    soldes_par_mode = {}
    for mode in MODES_PAIEMENT_CAISSE:
        entrees_mode = sum(
            float(m.montant or 0)
            for m in mouvements
            if m.sens == "ENTREE" and (m.mode_paiement or "Espèces") == mode
        )
        sorties_mode = sum(
            float(m.montant or 0)
            for m in mouvements
            if m.sens == "SORTIE" and (m.mode_paiement or "Espèces") == mode
        )
        soldes_par_mode[mode] = entrees_mode - sorties_mode

    return {
        "total_entrees": total_entrees,
        "total_sorties": total_sorties,
        "solde_global": solde_global,
        "soldes_par_mode": soldes_par_mode,
    }


def _categorie_cotisation(type_cotisation: Optional[str]) -> str:
    mapping = {
        "Adhésion": "Adhésion",
        "Mensuelle": "Cotisation mensuelle",
        "Exceptionnelle": "Cotisation exceptionnelle",
    }
    return mapping.get(type_cotisation or "", "Cotisation mensuelle")


def synchroniser_cotisation_caisse(
    db: Session, cotisation: Cotisation, utilisateur_id: Optional[int] = None
) -> None:
    # Si un statut non payé est ajouté plus tard, seule une cotisation payée entre en caisse
    if getattr(cotisation, "statut", "Payée") not in (None, "Payée", "Payé"):
        supprimer_cotisation_caisse(db, cotisation.id)
        return

    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.cotisation_id == cotisation.id).first()
    nom_membre = cotisation.membre.nom_complet if cotisation.membre else f"Membre #{cotisation.membre_id}"
    libelle = f"{cotisation.type_cotisation} — {nom_membre} ({cotisation.periode or cotisation.reference})"
    categorie = _categorie_cotisation(cotisation.type_cotisation)
    date_mvt = cotisation.date_paiement or date.today()

    if mvt is None:
        mvt = MouvementCaisse(
            reference=generer_reference_caisse(db, date_mvt),
            sens="ENTREE",
            categorie=categorie,
            libelle=libelle,
            montant=float(cotisation.montant),
            mode_paiement=cotisation.mode_paiement or "Espèces",
            date_mouvement=date_mvt,
            piece_justificative=cotisation.reference,
            cotisation_id=cotisation.id,
            evenement_id=cotisation.evenement_id,
            membre_id=cotisation.membre_id,
            utilisateur_id=utilisateur_id,
        )
        db.add(mvt)
    else:
        mvt.sens = "ENTREE"
        mvt.categorie = categorie
        mvt.libelle = libelle
        mvt.montant = float(cotisation.montant)
        mvt.mode_paiement = cotisation.mode_paiement or "Espèces"
        mvt.date_mouvement = date_mvt
        mvt.piece_justificative = cotisation.reference
        mvt.evenement_id = cotisation.evenement_id
        mvt.membre_id = cotisation.membre_id
        if utilisateur_id is not None:
            mvt.utilisateur_id = utilisateur_id


def supprimer_cotisation_caisse(db: Session, cotisation_id: int) -> None:
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.cotisation_id == cotisation_id).first()
    if mvt is not None:
        db.delete(mvt)


def synchroniser_prestation_caisse(
    db: Session, prestation: Prestation, utilisateur_id: Optional[int] = None
) -> None:
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.prestation_id == prestation.id).first()

    # Une prestation n'est une sortie de caisse effective que lorsqu'elle est "Versée"
    if prestation.statut != "Versée":
        if mvt is not None:
            db.delete(mvt)
        return

    nom_membre = prestation.membre.nom_complet if prestation.membre else f"Membre #{prestation.membre_id}"
    libelle = f"Prestation ({prestation.type_evenement}) — {nom_membre}"
    date_mvt = prestation.date_demande or date.today()

    if mvt is None:
        mvt = MouvementCaisse(
            reference=generer_reference_caisse(db, date_mvt),
            sens="SORTIE",
            categorie="Prestation sociale",
            libelle=libelle,
            montant=float(prestation.montant_alloue),
            mode_paiement="Espèces",
            date_mouvement=date_mvt,
            piece_justificative=prestation.reference,
            prestation_id=prestation.id,
            membre_id=prestation.membre_id,
            utilisateur_id=utilisateur_id,
        )
        db.add(mvt)
    else:
        mvt.sens = "SORTIE"
        mvt.categorie = "Prestation sociale"
        mvt.libelle = libelle
        mvt.montant = float(prestation.montant_alloue)
        mvt.date_mouvement = date_mvt
        mvt.piece_justificative = prestation.reference
        mvt.membre_id = prestation.membre_id
        if utilisateur_id is not None:
            mvt.utilisateur_id = utilisateur_id


def supprimer_prestation_caisse(db: Session, prestation_id: int) -> None:
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.prestation_id == prestation_id).first()
    if mvt is not None:
        db.delete(mvt)


def synchroniser_depense_evenement_caisse(
    db: Session,
    depense: DepenseEvenement,
    titre_evenement: str,
    utilisateur_id: Optional[int] = None,
) -> None:
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.depense_evenement_id == depense.id).first()
    date_mvt = depense.date_depense.date() if getattr(depense, "date_depense", None) else date.today()
    libelle = f"{depense.libelle} — {titre_evenement}"

    if mvt is None:
        mvt = MouvementCaisse(
            reference=generer_reference_caisse(db, date_mvt),
            sens="SORTIE",
            categorie="Dépense événement",
            libelle=libelle,
            montant=float(depense.montant_fcfa),
            mode_paiement="Espèces",
            date_mouvement=date_mvt,
            piece_justificative=depense.notes or None,
            depense_evenement_id=depense.id,
            evenement_id=depense.evenement_id,
            utilisateur_id=utilisateur_id,
        )
        db.add(mvt)
    else:
        mvt.sens = "SORTIE"
        mvt.categorie = "Dépense événement"
        mvt.libelle = libelle
        mvt.montant = float(depense.montant_fcfa)
        mvt.date_mouvement = date_mvt
        mvt.piece_justificative = depense.notes or None
        mvt.evenement_id = depense.evenement_id
        if utilisateur_id is not None:
            mvt.utilisateur_id = utilisateur_id


def supprimer_depense_evenement_caisse(db: Session, depense_id: int) -> None:
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.depense_evenement_id == depense_id).first()
    if mvt is not None:
        db.delete(mvt)


router = APIRouter(prefix="/caisse", tags=["Caisse"])
from pathlib import Path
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
    return int(val) if val.isdigit() else None


def _filtrer_requete(
    db: Session,
    q: Optional[str] = "",
    sens: Optional[str] = "",
    categorie: Optional[str] = "",
    mode_paiement: Optional[str] = "",
    mois: Optional[str] = "",
):
    query = db.query(MouvementCaisse)

    if q and q.strip():
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                MouvementCaisse.reference.ilike(search),
                MouvementCaisse.libelle.ilike(search),
                MouvementCaisse.categorie.ilike(search),
                MouvementCaisse.piece_justificative.ilike(search),
            )
        )

    if sens in ("ENTREE", "SORTIE"):
        query = query.filter(MouvementCaisse.sens == sens)

    if categorie and categorie.strip():
        query = query.filter(MouvementCaisse.categorie == categorie.strip())

    if mode_paiement and mode_paiement.strip():
        query = query.filter(MouvementCaisse.mode_paiement == mode_paiement.strip())

    if mois and mois.strip():
        m_str = mois.strip()
        if len(m_str) == 7 and "-" in m_str:
            try:
                annee, num_mois = map(int, m_str.split("-"))
                debut_mois = date(annee, num_mois, 1)
                if num_mois == 12:
                    fin_mois = date(annee + 1, 1, 1)
                else:
                    fin_mois = date(annee, num_mois + 1, 1)
                query = query.filter(
                    MouvementCaisse.date_mouvement >= debut_mois,
                    MouvementCaisse.date_mouvement < fin_mois,
                )
            except ValueError:
                pass

    return query


@router.get("/", response_class=HTMLResponse)
def journal_caisse(
    request: Request,
    q: Optional[str] = "",
    sens: Optional[str] = "",
    categorie: Optional[str] = "",
    mode_paiement: Optional[str] = "",
    mois: Optional[str] = "",
    erreur: Optional[str] = None,
    succes: Optional[str] = None,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    query = _filtrer_requete(db, q=q, sens=sens, categorie=categorie, mode_paiement=mode_paiement, mois=mois)
    mouvements = query.order_by(MouvementCaisse.date_mouvement.desc(), MouvementCaisse.id.desc()).all()

    total_entrees_filtrees = sum(float(m.montant or 0) for m in mouvements if m.sens == "ENTREE")
    total_sorties_filtrees = sum(float(m.montant or 0) for m in mouvements if m.sens == "SORTIE")
    solde_filtre = total_entrees_filtrees - total_sorties_filtrees

    soldes_globaux = calculer_soldes_caisse(db)
    evenements = db.query(Evenement).order_by(Evenement.date_debut.desc()).all()

    stats = {
        "solde_global": soldes_globaux["solde_global"],
        "total_entrees_global": soldes_globaux["total_entrees"],
        "total_sorties_global": soldes_globaux["total_sorties"],
        "total_entrees_filtrees": total_entrees_filtrees,
        "total_sorties_filtrees": total_sorties_filtrees,
        "solde_filtre": solde_filtre,
        "nb_mouvements": len(mouvements),
        "soldes_par_mode": soldes_globaux["soldes_par_mode"],
    }

    return templates.TemplateResponse(
        request,
        "caisse.html",
        {
            "utilisateur": utilisateur,
            "mouvements": mouvements,
            "evenements": evenements,
            "categories_entree": CATEGORIES_ENTREE,
            "categories_sortie": CATEGORIES_SORTIE,
            "modes_paiement": MODES_PAIEMENT_CAISSE,
            "stats": stats,
            "q": q or "",
            "sens": sens or "",
            "categorie": categorie or "",
            "mode_paiement": mode_paiement or "",
            "mois": mois or "",
            "erreur": erreur,
            "succes": succes,
            "today": date.today().isoformat(),
        },
    )


@router.get("/export-csv")
def exporter_caisse_csv(
    q: Optional[str] = "",
    sens: Optional[str] = "",
    categorie: Optional[str] = "",
    mode_paiement: Optional[str] = "",
    mois: Optional[str] = "",
    db: Session = Depends(get_db),
    _: Utilisateur = Depends(exiger_roles("admin", "tresorier", "lecteur")),
):
    query = _filtrer_requete(db, q=q, sens=sens, categorie=categorie, mode_paiement=mode_paiement, mois=mois)
    mouvements = query.order_by(MouvementCaisse.date_mouvement.desc(), MouvementCaisse.id.desc()).all()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Reference",
            "Date",
            "Sens",
            "Categorie",
            "Libelle",
            "Mode de paiement",
            "Montant (FCFA)",
            "Piece justificative",
        ]
    )

    for m in mouvements:
        signe = "+" if m.sens == "ENTREE" else "-"
        writer.writerow(
            [
                m.reference,
                m.date_mouvement.isoformat() if m.date_mouvement else "",
                "Entrée" if m.sens == "ENTREE" else "Sortie",
                m.categorie,
                m.libelle,
                m.mode_paiement or "Espèces",
                f"{signe}{float(m.montant or 0):.0f}",
                m.piece_justificative or "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="journal_caisse.csv"'},
    )


@router.post("/ajouter")
def ajouter_mouvement_caisse(
    sens: str = Form(...),
    categorie: str = Form(...),
    libelle: str = Form(...),
    montant: float = Form(...),
    mode_paiement: str = Form("Espèces"),
    date_mouvement: Optional[str] = Form(None),
    piece_justificative: Optional[str] = Form(None),
    evenement_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    sens_clean = (sens or "").strip().upper()
    if sens_clean not in ("ENTREE", "SORTIE"):
        return RedirectResponse(url="/caisse?erreur=sens", status_code=303)

    if not libelle or not libelle.strip():
        return RedirectResponse(url="/caisse?erreur=libelle", status_code=303)

    if montant is None or float(montant) <= 0:
        return RedirectResponse(url="/caisse?erreur=montant", status_code=303)

    montant_val = float(montant)
    mode_clean = (mode_paiement or "Espèces").strip()

    if sens_clean == "SORTIE":
        soldes = calculer_soldes_caisse(db)
        dispo_mode = soldes["soldes_par_mode"].get(mode_clean, 0.0)
        if montant_val > dispo_mode:
            return RedirectResponse(url="/caisse?erreur=solde_insuffisant", status_code=303)

    ev_id = _parser_evenement_id(evenement_id)
    if ev_id is not None and db.query(Evenement).filter(Evenement.id == ev_id).first() is None:
        ev_id = None

    date_mvt = _parser_date(date_mouvement, date.today())

    nouveau = MouvementCaisse(
        reference=generer_reference_caisse(db, date_mvt),
        sens=sens_clean,
        categorie=categorie.strip() or ("Autre entrée" if sens_clean == "ENTREE" else "Frais divers"),
        libelle=libelle.strip(),
        montant=montant_val,
        mode_paiement=mode_clean,
        date_mouvement=date_mvt,
        piece_justificative=piece_justificative.strip() if piece_justificative and piece_justificative.strip() else None,
        evenement_id=ev_id,
        utilisateur_id=utilisateur.id if utilisateur else None,
    )
    db.add(nouveau)
    db.commit()
    return RedirectResponse(url="/caisse?succes=ajoute", status_code=303)


@router.post("/supprimer/{mouvement_id}")
def supprimer_mouvement_caisse(
    mouvement_id: int,
    db: Session = Depends(get_db),
    _: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    mvt = db.query(MouvementCaisse).filter(MouvementCaisse.id == mouvement_id).first()
    if not mvt:
        raise HTTPException(status_code=404, detail="Mouvement introuvable")

    if mvt.cotisation_id is not None or mvt.prestation_id is not None or mvt.depense_evenement_id is not None:
        return RedirectResponse(url="/caisse?erreur=mouvement_lie", status_code=303)

    db.delete(mvt)
    db.commit()
    return RedirectResponse(url="/caisse?succes=supprime", status_code=303)






@router.post("/resynchroniser-cotisations")
def resynchroniser_toutes_cotisations(
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "tresorier")),
):
    cotisations = db.query(Cotisation).options(joinedload(Cotisation.membre)).all()
    for c in cotisations:
        synchroniser_cotisation_caisse(db, c, utilisateur_id=utilisateur.id if utilisateur else None)
    db.commit()
    return RedirectResponse(url="/caisse?succes=ajoute", status_code=303)