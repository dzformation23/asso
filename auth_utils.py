import os
import hashlib
import hmac
from typing import TYPE_CHECKING, Callable, Optional
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from database import get_db

if TYPE_CHECKING:
    from models import Utilisateur

ROLES_VALIDES = {"admin", "tresorier", "secretaire", "lecteur"}


def hasher_mot_de_passe(mot_de_passe: str) -> str:
    sel = os.urandom(16).hex()
    iterations = 120_000
    cle = hashlib.pbkdf2_hmac(
        "sha256",
        mot_de_passe.encode("utf-8"),
        sel.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${sel}${cle}"


def verifier_mot_de_passe(mot_de_passe: str, hash_stocke: str) -> bool:
    try:
        algorithme, iterations_str, sel, cle_attendue = hash_stocke.split("$", 3)
        if algorithme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_str)
        cle_calculee = hashlib.pbkdf2_hmac(
            "sha256",
            mot_de_passe.encode("utf-8"),
            sel.encode("utf-8"),
            iterations,
        ).hex()
        return hmac.compare_digest(cle_calculee, cle_attendue)
    except (ValueError, TypeError):
        return False


def get_utilisateur_courant(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional["Utilisateur"]:
    from models import Utilisateur

    user_id = request.session.get("user_id")
    if not user_id:
        return None
    utilisateur = db.query(Utilisateur).filter(Utilisateur.id == user_id).first()
    if not utilisateur or not utilisateur.actif:
        request.session.pop("user_id", None)
        return None
    return utilisateur


def exiger_connexion(
    utilisateur: Optional["Utilisateur"] = Depends(get_utilisateur_courant),
) -> "Utilisateur":
    if not utilisateur:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/connexion"},
        )
    return utilisateur


def exiger_roles(*roles_autorises: str) -> Callable:
    roles_set = {r.lower() for r in roles_autorises}

    def verification(
        utilisateur: "Utilisateur" = Depends(exiger_connexion),
    ) -> "Utilisateur":
        role_actuel = (utilisateur.role or "").lower()
        if role_actuel == "admin" or role_actuel in roles_set:
            return utilisateur
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Accès refusé : rôle insuffisant pour cette action.",
        )

    return verification