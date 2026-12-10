from datetime import datetime, date
from sqlalchemy import Column, Integer, String, Float, Date, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from database import Base


class Utilisateur(Base):
    __tablename__ = "utilisateurs"

    id = Column(Integer, primary_key=True, index=True)
    nom_complet = Column(String(120), nullable=False)
    identifiant = Column(String(100), unique=True, index=True, nullable=False)
    mot_de_passe_hash = Column(String(255), nullable=False)
    role = Column(String(30), default="lecteur", nullable=False)  # admin | tresorier | secretaire | lecteur
    photo_url = Column(String(255), nullable=True)
    actif = Column(Boolean, default=True, nullable=False)
    date_creation = Column(DateTime, default=datetime.utcnow, nullable=False)


class Membre(Base):
    __tablename__ = "membres"

    id = Column(Integer, primary_key=True, index=True)
    matricule = Column(String(30), unique=True, index=True, nullable=False)  # Ex: MUT-2026-0001
    nom = Column(String(100), nullable=False)
    prenoms = Column(String(150), nullable=False)
    sexe = Column(String(10), nullable=False)  # M / F
    date_naissance = Column(Date, nullable=True)
    telephone = Column(String(30), nullable=False)
    whatsapp = Column(String(30), nullable=True)
    email = Column(String(120), nullable=True)
    localite = Column(String(150), nullable=True)
    profession = Column(String(100), nullable=True)

    # Rôle & Statut dans la mutuelle
    fonction = Column(String(100), default="Membre simple")
    statut = Column(String(30), default="Actif")  # Actif, Suspendu, Radié, Décédé
    date_adhesion = Column(Date, default=date.today)
    photo = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relations
    ayants_droit = relationship("AyantDroit", back_populates="membre", cascade="all, delete-orphan")
    cotisations = relationship("Cotisation", back_populates="membre")
    prestations = relationship("Prestation", back_populates="membre")

    @property
    def nom_complet(self):
        return f"{self.nom.upper()} {self.prenoms}"

    @property
    def peut_etre_supprime(self):
        # Intégrité : interdit de supprimer un membre avec historique de cotisation ou prestation
        return len(self.cotisations) == 0 and len(self.prestations) == 0


class AyantDroit(Base):
    __tablename__ = "ayants_droit"

    id = Column(Integer, primary_key=True, index=True)
    membre_id = Column(Integer, ForeignKey("membres.id"), nullable=False)
    nom_complet = Column(String(150), nullable=False)
    lien_parente = Column(String(50), nullable=False)  # Conjoint(e), Enfant, Père/Mère
    date_naissance = Column(Date, nullable=True)
    telephone = Column(String(30), nullable=True)

    membre = relationship("Membre", back_populates="ayants_droit")


class Cotisation(Base):
    __tablename__ = "cotisations"

    id = Column(Integer, primary_key=True, index=True)
    reference = Column(String(40), unique=True, nullable=False)
    membre_id = Column(Integer, ForeignKey("membres.id"), nullable=False)
    evenement_id = Column(Integer, ForeignKey("evenements.id"), nullable=True)
    type_cotisation = Column(String(50), default="Mensuelle")
    periode = Column(String(20), nullable=True)
    montant = Column(Float, nullable=False)
    mode_paiement = Column(String(40), default="Espèces")
    date_paiement = Column(Date, default=date.today)
    observation = Column(String(255), nullable=True)

    membre = relationship("Membre", back_populates="cotisations")
    evenement = relationship("Evenement")

class Prestation(Base):
    __tablename__ = "prestations"

    id = Column(Integer, primary_key=True, index=True)
    reference = Column(String(40), unique=True, nullable=False)
    membre_id = Column(Integer, ForeignKey("membres.id"), nullable=False)
    type_evenement = Column(String(80), nullable=False)
    montant_alloue = Column(Float, nullable=False)
    statut = Column(String(30), default="Validée")
    date_demande = Column(Date, default=date.today)
    description = Column(Text, nullable=True)

    membre = relationship("Membre", back_populates="prestations")


class TransactionPaiement(Base):
    __tablename__ = "transactions_paiement"

    id = Column(Integer, primary_key=True, index=True)
    transaction_id = Column(String(60), unique=True, index=True, nullable=False)
    membre_id = Column(Integer, ForeignKey("membres.id"), nullable=False)
    evenement_id = Column(Integer, ForeignKey("evenements.id"), nullable=True)
    type_cotisation = Column(String(50), default="Mensuelle", nullable=False)
    periode = Column(String(20), nullable=True)
    montant = Column(Float, nullable=False)
    fournisseur = Column(String(30), default="CinetPay", nullable=False)
    operateur = Column(String(40), nullable=True)
    statut = Column(String(20), default="EN_ATTENTE", nullable=False)
    cotisation_id = Column(Integer, ForeignKey("cotisations.id"), nullable=True)
    date_creation = Column(DateTime, default=datetime.utcnow, nullable=False)
    date_validation = Column(DateTime, nullable=True)

    membre = relationship("Membre")
    cotisation = relationship("Cotisation")


class Evenement(Base):
    __tablename__ = "evenements"

    id = Column(Integer, primary_key=True, index=True)
    titre = Column(String(180), nullable=False)
    categorie = Column(String(60), nullable=False, default="assemblee")  # assemblee, reunion, ceremonie, solidarite, autre
    date_debut = Column(DateTime, nullable=False)
    lieu = Column(String(180), nullable=True)
    description = Column(Text, nullable=True)
    budget_fcfa = Column(Integer, nullable=False, default=0)
    statut = Column(String(30), nullable=False, default="planifie")  # planifie, termine, annule
    createur_id = Column(Integer, ForeignKey("utilisateurs.id"), nullable=True)
    cree_le = Column(DateTime, default=datetime.utcnow)

    participations = relationship("ParticipationEvenement", back_populates="evenement", cascade="all, delete-orphan")
    depenses = relationship("DepenseEvenement", back_populates="evenement", cascade="all, delete-orphan")


class ParticipationEvenement(Base):
    __tablename__ = "participations_evenement"

    id = Column(Integer, primary_key=True, index=True)
    evenement_id = Column(Integer, ForeignKey("evenements.id", ondelete="CASCADE"), nullable=False)
    membre_id = Column(Integer, ForeignKey("membres.id", ondelete="CASCADE"), nullable=False)
    statut_presence = Column(String(30), nullable=False, default="confirme")  # confirme, present, absent
    inscrit_le = Column(DateTime, default=datetime.utcnow)

    evenement = relationship("Evenement", back_populates="participations")
    membre = relationship("Membre")


class DepenseEvenement(Base):
    __tablename__ = "depenses_evenement"

    id = Column(Integer, primary_key=True, index=True)
    evenement_id = Column(
        Integer,
        ForeignKey("evenements.id", ondelete="RESTRICT"),
        nullable=False,
    )
    libelle = Column(String(180), nullable=False)
    montant_fcfa = Column(Integer, nullable=False)
    date_depense = Column(DateTime, default=datetime.utcnow, nullable=False)
    notes = Column(Text, nullable=True)

    evenement = relationship("Evenement", back_populates="depenses")



class MouvementCaisse(Base):
    __tablename__ = "mouvements_caisse"

    id = Column(Integer, primary_key=True, index=True)
    reference = Column(String(40), unique=True, nullable=False)
    sens = Column(String(10), nullable=False)  # "ENTREE" ou "SORTIE"
    categorie = Column(String(60), nullable=False)
    libelle = Column(String(255), nullable=False)
    montant = Column(Float, nullable=False)
    mode_paiement = Column(String(40), default="Espèces")
    date_mouvement = Column(Date, default=date.today)
    piece_justificative = Column(String(120), nullable=True)

    # Liens optionnels pour synchronisation automatique sans doublon
    cotisation_id = Column(Integer, ForeignKey("cotisations.id", ondelete="CASCADE"), nullable=True, unique=True)
    prestation_id = Column(Integer, ForeignKey("prestations.id", ondelete="CASCADE"), nullable=True, unique=True)
    depense_evenement_id = Column(Integer, ForeignKey("depenses_evenement.id", ondelete="CASCADE"), nullable=True, unique=True)
    evenement_id = Column(Integer, ForeignKey("evenements.id"), nullable=True)
    membre_id = Column(Integer, ForeignKey("membres.id"), nullable=True)
    utilisateur_id = Column(Integer, ForeignKey("utilisateurs.id"), nullable=True)

    membre = relationship("Membre")
    evenement = relationship("Evenement")
    utilisateur = relationship("Utilisateur")


class Configuration(Base):
    __tablename__ = "configurations"

    cle = Column(String(100), primary_key=True, index=True)
    valeur = Column(Text, nullable=True)



class JournalAction(Base):
    __tablename__ = "journal_actions"

    id = Column(Integer, primary_key=True, index=True)
    utilisateur_id = Column(Integer, ForeignKey("utilisateurs.id", ondelete="SET NULL"), nullable=True)
    utilisateur_nom = Column(String(120), nullable=False)
    utilisateur_role = Column(String(30), nullable=False)
    module = Column(String(50), nullable=False)      # Ex: Paiements, Utilisateurs, Cotisations, Membres, Caisse
    action = Column(String(80), nullable=False)      # Ex: Création, Modification, Suppression, Connexion
    details = Column(Text, nullable=False)           # Description précise de l'action
    adresse_ip = Column(String(45), nullable=True)
    date_action = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    utilisateur = relationship("Utilisateur")    