import csv
import io
from pathlib import Path
from datetime import date, datetime
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth_utils import exiger_roles
from config_utils import enregistrer_action
from database import get_db
from models import AyantDroit, Membre, Utilisateur

router = APIRouter(prefix="/membres", tags=["Membres"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _parser_date(valeur: Optional[str], defaut: Optional[date] = None) -> Optional[date]:
    if not valeur or not valeur.strip():
        return defaut
    try:
        return datetime.strptime(valeur.strip(), "%Y-%m-%d").date()
    except ValueError:
        return defaut


def generer_matricule(db: Session) -> str:
    annee = datetime.now().year
    dernier = db.query(Membre).order_by(Membre.id.desc()).first()
    numero = (dernier.id + 1) if dernier else 1
    return f"MUT-{annee}-{numero:04d}"


@router.get("/", response_class=HTMLResponse)
def liste_membres(
    request: Request,
    q: Optional[str] = "",
    statut: Optional[str] = "",
    erreur: Optional[str] = None,
    succes: Optional[str] = None,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire", "lecteur")),
):
    query = db.query(Membre)
    if q:
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Membre.matricule.ilike(search),
                Membre.nom.ilike(search),
                Membre.prenoms.ilike(search),
                Membre.telephone.ilike(search),
                Membre.whatsapp.ilike(search),
                Membre.localite.ilike(search),
                Membre.profession.ilike(search),
            )
        )
    if statut:
        query = query.filter(Membre.statut == statut)

    membres = query.order_by(Membre.id.desc()).all()
    stats = {
        "total": db.query(Membre).count(),
        "actifs": db.query(Membre).filter(Membre.statut == "Actif").count(),
        "suspendus": db.query(Membre).filter(Membre.statut == "Suspendu").count(),
        "ayants_droit": db.query(AyantDroit).count(),
    }

    return templates.TemplateResponse(
        request,
        "membres.html",
        {
            "utilisateur": utilisateur,
            "membres": membres,
            "stats": stats,
            "q": q or "",
            "statut": statut or "",
            "erreur": erreur,
            "succes": succes,
            "today": date.today().isoformat(),
        },
    )


@router.get("/export-csv")
def exporter_membres_csv(
    q: Optional[str] = "",
    statut: Optional[str] = "",
    db: Session = Depends(get_db),
    _: Utilisateur = Depends(exiger_roles("admin", "secretaire", "lecteur")),
):
    query = db.query(Membre)
    if q:
        search = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Membre.matricule.ilike(search),
                Membre.nom.ilike(search),
                Membre.prenoms.ilike(search),
                Membre.telephone.ilike(search),
                Membre.whatsapp.ilike(search),
                Membre.localite.ilike(search),
                Membre.profession.ilike(search),
            )
        )
    if statut:
        query = query.filter(Membre.statut == statut)

    membres = query.order_by(Membre.id.desc()).all()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Matricule",
            "Nom",
            "Prenoms",
            "Nom complet",
            "Sexe",
            "Telephone",
            "WhatsApp",
            "Localite",
            "Profession",
            "Fonction",
            "Statut",
            "Date adhesion",
            "Nb ayants droit",
            "Notes",
        ]
    )

    for m in membres:
        writer.writerow(
            [
                m.matricule,
                m.nom,
                m.prenoms,
                m.nom_complet,
                m.sexe,
                m.telephone,
                m.whatsapp or "",
                m.localite or "",
                m.profession or "",
                m.fonction or "",
                m.statut,
                m.date_adhesion.isoformat() if m.date_adhesion else "",
                len(m.ayants_droit),
                m.notes or "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="membres.csv"'},
    )


@router.post("/ajouter")
def ajouter_membre(
    request: Request,
    nom: str = Form(...),
    prenoms: str = Form(...),
    sexe: str = Form(...),
    telephone: str = Form(...),
    whatsapp: Optional[str] = Form(None),
    localite: Optional[str] = Form(None),
    profession: Optional[str] = Form(None),
    fonction: str = Form("Membre simple"),
    statut: str = Form("Actif"),
    date_adhesion: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire")),
):
    adhesion = _parser_date(date_adhesion, date.today())
    nouveau = Membre(
        matricule=generer_matricule(db),
        nom=nom.strip().upper(),
        prenoms=prenoms.strip().title(),
        sexe=sexe,
        telephone=telephone.strip(),
        whatsapp=whatsapp.strip() if whatsapp and whatsapp.strip() else telephone.strip(),
        localite=localite.strip() if localite else "",
        profession=profession.strip() if profession else "",
        fonction=fonction.strip() if fonction else "Membre simple",
        statut=statut or "Actif",
        date_adhesion=adhesion,
        notes=notes.strip() if notes else None,
    )
    db.add(nouveau)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Membres",
        action="Création membre",
        details=f"Adhésion de {nouveau.nom_complet} ({nouveau.matricule}) — Tél: {nouveau.telephone}, Statut: {nouveau.statut}",
        request=request,
    )
    return RedirectResponse(url="/membres?succes=ajoute", status_code=303)


@router.post("/modifier/{membre_id}")
def modifier_membre(
    request: Request,
    membre_id: int,
    nom: str = Form(...),
    prenoms: str = Form(...),
    sexe: str = Form(...),
    telephone: str = Form(...),
    whatsapp: Optional[str] = Form(None),
    localite: Optional[str] = Form(None),
    profession: Optional[str] = Form(None),
    fonction: str = Form("Membre simple"),
    statut: str = Form("Actif"),
    date_adhesion: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    membre.nom = nom.strip().upper()
    membre.prenoms = prenoms.strip().title()
    membre.sexe = sexe
    membre.telephone = telephone.strip()
    membre.whatsapp = whatsapp.strip() if whatsapp and whatsapp.strip() else telephone.strip()
    membre.localite = localite.strip() if localite else ""
    membre.profession = profession.strip() if profession else ""
    membre.fonction = fonction.strip() if fonction else "Membre simple"
    membre.statut = statut or "Actif"
    if date_adhesion:
        membre.date_adhesion = _parser_date(date_adhesion, membre.date_adhesion)
    membre.notes = notes.strip() if notes else None

    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Membres",
        action="Modification membre",
        details=f"Mise à jour de {membre.nom_complet} ({membre.matricule}) — Fonction: {membre.fonction}, Statut: {membre.statut}",
        request=request,
    )
    return RedirectResponse(url="/membres?succes=modifie", status_code=303)


@router.post("/supprimer/{membre_id}")
def supprimer_membre(
    request: Request,
    membre_id: int,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")
    if not membre.peut_etre_supprime:
        return RedirectResponse(url="/membres?erreur=historique", status_code=303)

    nom_supprime = membre.nom_complet
    matricule_supprime = membre.matricule

    db.delete(membre)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Membres",
        action="Suppression membre",
        details=f"Suppression du dossier de {nom_supprime} ({matricule_supprime})",
        request=request,
    )
    return RedirectResponse(url="/membres?succes=supprime", status_code=303)


@router.get("/{membre_id}/ayants-droit")
def lister_ayants_droit(
    membre_id: int,
    db: Session = Depends(get_db),
    _: Utilisateur = Depends(exiger_roles("admin", "secretaire", "lecteur")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    return {
        "membre_id": membre.id,
        "matricule": membre.matricule,
        "nom_complet": membre.nom_complet,
        "ayants_droit": [
            {
                "id": ad.id,
                "nom_complet": ad.nom_complet,
                "lien_parente": ad.lien_parente,
                "date_naissance": ad.date_naissance.isoformat() if ad.date_naissance else None,
                "telephone": ad.telephone,
            }
            for ad in membre.ayants_droit
        ],
    }


@router.post("/{membre_id}/ayants-droit/ajouter")
def ajouter_ayant_droit(
    request: Request,
    membre_id: int,
    nom_complet: str = Form(...),
    lien_parente: str = Form(...),
    date_naissance: Optional[str] = Form(None),
    telephone: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire")),
):
    membre = db.query(Membre).filter(Membre.id == membre_id).first()
    if not membre:
        raise HTTPException(status_code=404, detail="Membre introuvable")

    parsed_date = _parser_date(date_naissance, None)

    nouvel_ad = AyantDroit(
        membre_id=membre.id,
        nom_complet=nom_complet.strip(),
        lien_parente=lien_parente,
        date_naissance=parsed_date,
        telephone=telephone.strip() if telephone else None,
    )
    db.add(nouvel_ad)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Membres",
        action="Ajout ayant droit",
        details=f"Ajout de {nouvel_ad.nom_complet} ({nouvel_ad.lien_parente}) rattaché à {membre.nom_complet} ({membre.matricule})",
        request=request,
    )
    return RedirectResponse(url="/membres?succes=ajoute", status_code=303)


@router.post("/ayants-droit/supprimer/{ayant_droit_id}")
def supprimer_ayant_droit(
    request: Request,
    ayant_droit_id: int,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin", "secretaire")),
):
    ad = db.query(AyantDroit).filter(AyantDroit.id == ayant_droit_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Ayant droit introuvable")

    nom_ad = ad.nom_complet
    lien_ad = ad.lien_parente
    nom_membre = ad.membre.nom_complet if ad.membre else f"Membre #{ad.membre_id}"

    db.delete(ad)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Membres",
        action="Suppression ayant droit",
        details=f"Retrait de {nom_ad} ({lien_ad}) du dossier de {nom_membre}",
        request=request,
    )
    return RedirectResponse(url="/membres?succes=supprime", status_code=303)