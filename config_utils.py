import os
from typing import Optional
from fastapi import Request
from sqlalchemy.orm import Session
from models import Configuration, JournalAction, Utilisateur


def get_config_paiement(db: Session) -> dict:
    """Récupère les paramètres de paiement depuis la BDD (avec fallback env)."""
    configs = {
        c.cle: c.valeur
        for c in db.query(Configuration)
        .filter(
            Configuration.cle.in_(
                ["cinetpay_api_key", "cinetpay_site_id", "wave_business_url"]
            )
        )
        .all()
    }
    return {
        "cinetpay_api_key": configs.get("cinetpay_api_key") or os.getenv("CINETPAY_API_KEY", ""),
        "cinetpay_site_id": configs.get("cinetpay_site_id") or os.getenv("CINETPAY_SITE_ID", ""),
        "wave_business_url": configs.get("wave_business_url") or os.getenv("WAVE_BUSINESS_URL", ""),
    }


def enregistrer_action(
    db: Session,
    utilisateur: Optional[Utilisateur],
    module: str,
    action: str,
    details: str,
    request: Optional[Request] = None,
):
    """Enregistre une trace dans le journal d'audit (sans faire planter l'action principale)."""
    ip = None
    if request and request.client:
        ip = request.client.host

    log = JournalAction(
        utilisateur_id=utilisateur.id if utilisateur else None,
        utilisateur_nom=utilisateur.nom_complet if utilisateur else "Système",
        utilisateur_role=utilisateur.role if utilisateur else "systeme",
        module=module,
        action=action,
        details=details,
        adresse_ip=ip,
    )
    db.add(log)
    db.commit()