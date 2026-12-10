from typing import Optional
from pathlib import Path
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from auth_utils import exiger_roles, hasher_mot_de_passe
from config_utils import enregistrer_action, get_config_paiement
from database import get_db
from models import Configuration, JournalAction, Membre, Utilisateur

router = APIRouter(
    prefix="/parametres",
    tags=["Paramètres"],
    dependencies=[Depends(exiger_roles("admin"))],
)
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

ROLES_DISPONIBLES = ["admin", "tresorier", "secretaire", "lecteur"]


def _formater_nom_membre(membre: Membre) -> str:
    if getattr(membre, "nom_complet", None):
        return str(membre.nom_complet).strip()
    nom = getattr(membre, "nom", "") or ""
    prenoms = getattr(membre, "prenoms", "") or ""
    return f"{nom} {prenoms}".strip()


@router.get("/", response_class=HTMLResponse)
def page_parametres(
    request: Request,
    succes: Optional[str] = None,
    erreur: Optional[str] = None,
    filtre_user: Optional[str] = None,
    filtre_module: Optional[str] = None,
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_roles("admin")),
):
    utilisateurs = db.query(Utilisateur).order_by(Utilisateur.id.asc()).all()
    membres = db.query(Membre).order_by(Membre.id.asc()).all()
    config_paiement = get_config_paiement(db)

    query_logs = db.query(JournalAction)
    if filtre_user and filtre_user.isdigit():
        query_logs = query_logs.filter(JournalAction.utilisateur_id == int(filtre_user))
    if filtre_module:
        query_logs = query_logs.filter(JournalAction.module == filtre_module)

    historique_actions = (
        query_logs.order_by(JournalAction.date_action.desc()).limit(200).all()
    )
    modules_disponibles = [
        m[0] for m in db.query(JournalAction.module).distinct().all() if m[0]
    ]

    return templates.TemplateResponse(
        request,
        "parametres.html",
        {
            "utilisateur": utilisateur,
            "utilisateurs": utilisateurs,
            "membres": membres,
            "roles": ROLES_DISPONIBLES,
            "config_paiement": config_paiement,
            "historique_actions": historique_actions,
            "modules_disponibles": modules_disponibles,
            "filtre_user": filtre_user or "",
            "filtre_module": filtre_module or "",
            "succes": succes,
            "erreur": erreur,
        },
    )


@router.post("/paiement")
def sauvegarder_config_paiement(
    request: Request,
    cinetpay_api_key: str = Form(""),
    cinetpay_site_id: str = Form(""),
    wave_business_url: str = Form(""),
    db: Session = Depends(get_db),
    utilisateur_courant: Utilisateur = Depends(exiger_roles("admin")),
):
    donnees = {
        "cinetpay_api_key": cinetpay_api_key.strip(),
        "cinetpay_site_id": cinetpay_site_id.strip(),
        "wave_business_url": wave_business_url.strip(),
    }

    if donnees["wave_business_url"] and not donnees["wave_business_url"].startswith(("http://", "https://")):
        return RedirectResponse(url="/parametres?erreur=url_wave", status_code=303)

    for cle, valeur in donnees.items():
        item = db.query(Configuration).filter(Configuration.cle == cle).first()
        if item:
            item.valeur = valeur
        else:
            db.add(Configuration(cle=cle, valeur=valeur))

    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur_courant,
        module="Paiements",
        action="Configuration API",
        details=(
            f"Mise à jour passerelles (CinetPay SITE_ID: {donnees['cinetpay_site_id'] or 'vide'}, "
            f"Wave: {'configuré' if donnees['wave_business_url'] else 'vide'})"
        ),
        request=request,
    )
    return RedirectResponse(url="/parametres?succes=paiement_modifie", status_code=303)


@router.post("/utilisateurs/ajouter")
def ajouter_utilisateur(
    request: Request,
    nom_complet: str = Form(""),
    identifiant: str = Form(...),
    mot_de_passe: str = Form(...),
    role: str = Form("lecteur"),
    actif: Optional[str] = Form("on"),
    membre_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur_courant: Utilisateur = Depends(exiger_roles("admin")),
):
    ident_clean = identifiant.strip().lower()
    nom_clean = nom_complet.strip()
    role_clean = role.strip().lower() if role else "lecteur"

    if membre_id and membre_id.isdigit():
        membre = db.query(Membre).filter(Membre.id == int(membre_id)).first()
        if not membre:
            return RedirectResponse(url="/parametres?erreur=champs", status_code=303)
        nom_membre = _formater_nom_membre(membre)
        if nom_membre:
            nom_clean = nom_membre

    if not ident_clean or not nom_clean:
        return RedirectResponse(url="/parametres?erreur=champs", status_code=303)

    if len(mot_de_passe) < 6:
        return RedirectResponse(url="/parametres?erreur=mdp", status_code=303)

    if role_clean not in ROLES_DISPONIBLES:
        role_clean = "lecteur"

    existant = (
        db.query(Utilisateur)
        .filter(Utilisateur.identifiant == ident_clean)
        .first()
    )
    if existant:
        return RedirectResponse(url="/parametres?erreur=doublon", status_code=303)

    nouvel_utilisateur = Utilisateur(
        nom_complet=nom_clean,
        identifiant=ident_clean,
        mot_de_passe_hash=hasher_mot_de_passe(mot_de_passe),
        role=role_clean,
        actif=bool(actif),
    )
    db.add(nouvel_utilisateur)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur_courant,
        module="Utilisateurs",
        action="Création compte",
        details=f"Création de {nom_clean} ({ident_clean}) avec le rôle '{role_clean}'",
        request=request,
    )
    return RedirectResponse(url="/parametres?succes=ajoute", status_code=303)


@router.post("/utilisateurs/{user_id}/modifier")
def modifier_utilisateur(
    request: Request,
    user_id: int,
    nom_complet: str = Form(...),
    role: str = Form(...),
    statut_actif: str = Form("1"),
    nouveau_mot_de_passe: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    utilisateur_courant: Utilisateur = Depends(exiger_roles("admin")),
):
    cible = db.query(Utilisateur).filter(Utilisateur.id == user_id).first()
    if not cible:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")

    role_clean = role.strip().lower()
    if role_clean not in ROLES_DISPONIBLES:
        role_clean = cible.role

    actif_bool = statut_actif == "1"

    if cible.id == utilisateur_courant.id and not actif_bool:
        return RedirectResponse(url="/parametres?erreur=auto_desactivation", status_code=303)

    cible.nom_complet = nom_complet.strip()
    cible.role = role_clean
    cible.actif = actif_bool

    mdp_change = False
    if nouveau_mot_de_passe and nouveau_mot_de_passe.strip():
        if len(nouveau_mot_de_passe.strip()) < 6:
            return RedirectResponse(url="/parametres?erreur=mdp", status_code=303)
        cible.mot_de_passe_hash = hasher_mot_de_passe(nouveau_mot_de_passe.strip())
        mdp_change = True

    db.commit()

    etat_txt = "Actif" if actif_bool else "Inactif"
    mdp_txt = " + mot de passe réinitialisé" if mdp_change else ""
    enregistrer_action(
        db=db,
        utilisateur=utilisateur_courant,
        module="Utilisateurs",
        action="Modification compte",
        details=f"Mise à jour de {cible.nom_complet} ({cible.identifiant}) : rôle={role_clean}, état={etat_txt}{mdp_txt}",
        request=request,
    )
    return RedirectResponse(url="/parametres?succes=modifie", status_code=303)