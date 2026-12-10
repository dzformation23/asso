import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from auth_utils import (
    exiger_connexion,
    get_utilisateur_courant,
    hasher_mot_de_passe,
    verifier_mot_de_passe,
)
from config_utils import enregistrer_action
from database import get_db
from models import Utilisateur

router = APIRouter(tags=["Authentification"])
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

UPLOAD_AVATAR_DIR = Path("static/uploads/avatars")
UPLOAD_AVATAR_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_AVATAR_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_AVATAR_SIZE = 2 * 1024 * 1024  # 2 Mo


@router.get("/connexion", response_class=HTMLResponse)
def page_connexion(
    request: Request,
    erreur: Optional[str] = None,
    utilisateur: Optional[Utilisateur] = Depends(get_utilisateur_courant),
):
    if utilisateur:
        return RedirectResponse(url="/dashboard", status_code=303)
    return templates.TemplateResponse(
        request,
        "connexion.html",
        {"erreur": erreur},
    )


@router.post("/connexion")
def soumettre_connexion(
    request: Request,
    identifiant: Optional[str] = Form(""),
    mot_de_passe: Optional[str] = Form(""),
    db: Session = Depends(get_db),
):
    ident_clean = (identifiant or "").strip().lower()
    mdp_clean = mot_de_passe or ""

    if not ident_clean or not mdp_clean:
        return RedirectResponse(url="/connexion?erreur=champs", status_code=303)

    utilisateur = (
        db.query(Utilisateur)
        .filter(Utilisateur.identifiant == ident_clean)
        .first()
    )

    if not utilisateur or not verifier_mot_de_passe(mdp_clean, utilisateur.mot_de_passe_hash):
        return RedirectResponse(url="/connexion?erreur=identifiants", status_code=303)

    if not utilisateur.actif:
        return RedirectResponse(url="/connexion?erreur=inactif", status_code=303)

    request.session["user_id"] = utilisateur.id

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Authentification",
        action="Connexion",
        details=f"Ouverture de session de {utilisateur.nom_complet} ({utilisateur.identifiant})",
        request=request,
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.get("/deconnexion")
def deconnexion(
    request: Request,
    db: Session = Depends(get_db),
    utilisateur: Optional[Utilisateur] = Depends(get_utilisateur_courant),
):
    if utilisateur:
        enregistrer_action(
            db=db,
            utilisateur=utilisateur,
            module="Authentification",
            action="Déconnexion",
            details=f"Fermeture de session de {utilisateur.nom_complet}",
            request=request,
        )
    request.session.clear()
    return RedirectResponse(url="/connexion", status_code=303)


@router.get("/profil", response_class=HTMLResponse)
def page_profil(
    request: Request,
    succes: Optional[str] = None,
    erreur: Optional[str] = None,
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    return templates.TemplateResponse(
        request,
        "profil.html",
        {
            "utilisateur": utilisateur,
            "succes": succes,
            "erreur": erreur,
        },
    )


@router.get("/manuel", response_class=HTMLResponse)
def page_manuel(
    request: Request,
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    return templates.TemplateResponse(
        request,
        "manuel.html",
        {"utilisateur": utilisateur},
    )


@router.post("/profil/photo")
async def mettre_a_jour_photo_profil(
    request: Request,
    photo_profil: UploadFile = File(...),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    ext = ALLOWED_AVATAR_TYPES.get(photo_profil.content_type or "")
    if not ext:
        return RedirectResponse(url="/profil?erreur=format_photo", status_code=303)

    contenu = await photo_profil.read()
    if len(contenu) > MAX_AVATAR_SIZE:
        return RedirectResponse(url="/profil?erreur=taille_photo", status_code=303)

    ancienne_photo = getattr(utilisateur, "photo_url", None)
    if ancienne_photo:
        ancien_nom = Path(ancienne_photo).name
        ancien_chemin = UPLOAD_AVATAR_DIR / ancien_nom
        if ancien_chemin.is_file():
            ancien_chemin.unlink(missing_ok=True)

    nom_fichier = f"{uuid.uuid4().hex}{ext}"
    (UPLOAD_AVATAR_DIR / nom_fichier).write_bytes(contenu)

    utilisateur.photo_url = f"/static/uploads/avatars/{nom_fichier}"
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Profil",
        action="Modification photo",
        details=f"Mise à jour de la photo de profil de {utilisateur.nom_complet}",
        request=request,
    )
    return RedirectResponse(url="/profil?succes=photo", status_code=303)


@router.post("/profil/mot-de-passe")
def changer_mot_de_passe(
    request: Request,
    ancien_mot_de_passe: str = Form(...),
    nouveau_mot_de_passe: str = Form(...),
    confirmation_mot_de_passe: str = Form(...),
    db: Session = Depends(get_db),
    utilisateur: Utilisateur = Depends(exiger_connexion),
):
    if not verifier_mot_de_passe(ancien_mot_de_passe, utilisateur.mot_de_passe_hash):
        return RedirectResponse(url="/profil?erreur=ancien", status_code=303)

    if len(nouveau_mot_de_passe) < 6:
        return RedirectResponse(url="/profil?erreur=taille", status_code=303)

    if nouveau_mot_de_passe != confirmation_mot_de_passe:
        return RedirectResponse(url="/profil?erreur=confirmation", status_code=303)

    utilisateur.mot_de_passe_hash = hasher_mot_de_passe(nouveau_mot_de_passe)
    db.commit()

    enregistrer_action(
        db=db,
        utilisateur=utilisateur,
        module="Profil",
        action="Modification sécurité",
        details=f"Changement de mot de passe par {utilisateur.nom_complet}",
        request=request,
    )
    return RedirectResponse(url="/profil?succes=1", status_code=303)