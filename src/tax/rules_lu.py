"""Ruleset fiscal LUXEMBOURG — année 2026 (cessions 2026).

Source normative v1 : ~/work/patrimony/FEUILLET-FISCAL-2026.md (validé Fred,
revue croisée 06/09/2026). Références : guichet.lu, ACD (impotsdirects
.public.lu), art. 99bis/99ter/100/115 LIR, circulaires ACD (100/1 ;
14/5-99/3-99bis/3 du 26/07/2018), loi du 22/05/2024 (seuil immobilier 2 → 5
ans, en vigueur 30/09/2025). Les points INCONFIRMÉS ne sont pas des
constantes : le moteur les émet comme warnings/assumptions.
"""

LU_2026 = {
    "version": "LU-2026",

    # --- Titres (cessions) — base : art. 99bis / 99ter / 100 LIR ---
    # Exonération : participation < 10 % du capital ET détenue > 6 mois.
    # Le taux marginal réel dépend du revenu du foyer → le moteur simule au
    # taux marginal d'HYPOTHÈSE (assumption ASSUME_TMI_LU), jamais de
    # constante « lu_max_rate ».
    "titres_exo_participation_max": 0.10,   # seuil strict : « plus de 10 % »
    "titres_exo_holding_months": 6,         # > 6 mois pour l'exonération
    "titres_speculation_months": 6,         # revente ≤ 6 mois = spéculation
    "titres_franchise_500": 500.0,          # bénéfice annuel < 500 € non imposable
    "titres_participation_window_years": 5,  # > 10 % à un moment des 5 dernières années
    # Participation importante (> 10 %, > 6 mois) : « revenu extraordinaire »,
    # moitié du taux global, max ≈ 21,4 % ; abattement 50 000 € (doublé en
    # imposition collective), réduit des abattements déjà utilisés sur 10 ans.
    "titres_half_rate_max": 0.214,
    "titres_abattement_50000": 50000.0,
    # Spéculation (< 6 mois) : « revenus nets divers », barème progressif.
    # Taux nominal plafond du barème 2026 : 42 % (au-delà de 234 870 €,
    # classe 1). Majoration fonds pour l'emploi : 7 % (revenu ≤ 150 k€
    # classe 1 / ≤ 300 k€ classe 2), 9 % au-delà.
    "bareme_top_nominal": 0.42,
    "fonds_emploi_7pct": 0.07,
    "fonds_emploi_9pct": 0.09,
    "cadep_1p4": 0.014,  # contribution assurance dépendance (revenus nets divers)
    # Moins-values : compensables avec les gains de même nature ; ni
    # reportables, ni imputables sur d'autres catégories.
    "titres_mv_non_reportables": True,

    # --- Assurance-vie (résident) ---
    # Art. 115 LIR n° 17 : capital touché du chef d'une assurance sur la vie
    # exonéré de l'IR. Contrats de prévoyance-vieillesse à primes déduites :
    # hors périmètre (imposition rectificative — non modélisée).
    "av_exoneree_art115": True,
    "av_rachat_6mois_note": "rachat très précoce < 6 mois : imposition au barème possible (INCONFIRMÉ officiel)",

    # --- Immobilier (résident, cessions 2026) ---
    # Loi du 22/05/2024 (paquet logement) : seuil porté de 2 à 5 ans, en
    # vigueur depuis le 30/09/2025. Le seuil de 2 ans est HISTORIQUE et ne
    # concerne pas les cessions 2026.
    "immo_speculation_years": 5,   # ≤ 5 ans → bénéfice de spéculation
    "immo_cession_half_rate_max": 0.21,  # > 5 ans : demi-taux global, max 21 %
    # Bénéfice de cession : abattement décennal 50 000 € (100 000 € en
    # imposition collective), réduit des abattements utilisés sur 10 ans
    # (assumption ASSUME_DECENNIAL_AVAILABLE).
    "immo_abattement_decennal": 50000.0,
    "immo_abattement_decennal_couple": 100000.0,
    "immo_franchise_500": 500.0,  # spéculation : bénéfice annuel < 500 €
    # Assiette > 5 ans : prix d'acquisition RÉÉVALUÉ par coefficients
    # monétaires (table ACD) — NON modélisés v1 → warning LU_IMMO_REVALUATION_NI
    # (sans réévaluation, la PV estimée est surestimée pour les détentions
    # longues ; jamais appliqués en silence).
    "immo_revaluation_note": "coefficients de réévaluation monétaire non appliqués (table ACD hors moteur v1)",
    # Résidence principale : exonérée quelle que soit la durée.
    "immo_exo_residence_principale": True,

    # --- Crypto (circulaire ACD 26/07/2018) ---
    # Biens incorporels ; gestion de patrimoine privé : gain > 6 mois non
    # imposable ; < 6 mois = spéculation (art. 99bis) ; franchise 500 €.
    # Coût : prix moyen pondéré (PMP) — pour une liquidation totale du
    # portefeuille, PV = valeur − coût (cohérent avec le coût Patrimony).
    "crypto_speculation_months": 6,
    "crypto_franchise_500": 500.0,
    "crypto_pmp_only": True,
    # Staking/minage = revenus (BNC/art. 14) — HORS PV ; cadre staking
    # INCONFIRMÉ (pas de texte ACD) → jamais calculé.
    "crypto_staking_inconfirme": True,
    # Détention substantielle d'un OPC > 10 % : non tranché selon la forme
    # juridique (INCONFIRMÉ) — le moteur traite les titres < 10 % par défaut.
    "opc_substantial_note": "participation > 10 % dans un OPC : INCONFIRMÉ (selon forme juridique)",

    # --- Revenus de l'année (fiscalité prévisionnelle, 2026.12.037) ---
    # Dividendes de sociétés pleinement imposables (LU, UE, pays à
    # convention) : exonérés à 50 % (art. 115 n° 15a LIR). Tranche exonérée
    # de 1 500 € par an sur les revenus de capitaux (3 000 € en imposition
    # collective), source guichet.lu. Intérêts versés par un agent payeur
    # luxembourgeois : retenue libératoire RELIBI de 20 % (option possible pour
    # un agent étranger), source impotsdirects.public.lu.
    "div_exo_50": 0.50,
    "rcm_tranche_exoneree": 1500.0,
    "rcm_tranche_exoneree_couple": 3000.0,
    "relibi": 0.20,

    # --- Barème du foyer (année d'imposition 2026 ; 2026.12.046) ---
    # Tarif de l'art. 118 LIR en vigueur depuis 2025 (Chambre des salariés,
    # « Droit fiscal, les salariés et leur déclaration d'impôt », 05/2026).
    # Classe 2 : splitting ; classe 1a : art. 120bis.
    "scale": [(0.0, 0.00), (13230.0, 0.08), (15435.0, 0.09), (17640.0, 0.10),
              (19845.0, 0.11), (22050.0, 0.12), (24255.0, 0.14), (26550.0, 0.16),
              (28845.0, 0.18), (31140.0, 0.20), (33435.0, 0.22), (35730.0, 0.24),
              (38025.0, 0.26), (40320.0, 0.28), (42615.0, 0.30), (44910.0, 0.32),
              (47205.0, 0.34), (49500.0, 0.36), (51795.0, 0.38), (54090.0, 0.39),
              (117450.0, 0.40), (176160.0, 0.41), (234870.0, 0.42)],
    "class_1a_ref": 79380.0,
    "class_1a_max_rate": 0.39,
    "solidarity_limit": 150000.0,     # 9 % au-delà (doublé en classe 2)
    "salary_costs_flat": 540.0,       # forfait frais d'obtention (un salarié)
    "special_expenses_flat": 480.0,   # forfait dépenses spéciales
}

# Année d'imposition 2027 : budget 2027 (projet n° 8800) voté le 16/12/2026,
# loi du 18/12/2026. Tarif relevé d'une tranche indiciaire (2,5 %) ; délai de
# spéculation des biens meubles (titres, crypto) porté de 6 à 12 mois pour les
# acquisitions à partir du 01/01/2027. Seuils relevés dans des publications
# spécialisées (financialservices.lu, Stibbe, Arendt), PAS dans le Mémorial,
# illisible lors de la vérification → notice LU_2027_UNCHECKED.
LU_2027 = {
    **LU_2026,
    "version": "LU-2027",
    "notice": "LU_2027_UNCHECKED",
    "scale": [(0.0, 0.00), (13565.0, 0.08), (15830.0, 0.09), (18095.0, 0.10),
              (20360.0, 0.11), (22625.0, 0.12), (24890.0, 0.14), (27245.0, 0.16),
              (29600.0, 0.18), (31955.0, 0.20), (34310.0, 0.22), (36665.0, 0.24),
              (39020.0, 0.26), (41375.0, 0.28), (43730.0, 0.30), (46085.0, 0.32),
              (48440.0, 0.34), (50795.0, 0.36), (53150.0, 0.38), (55505.0, 0.39),
              (120449.0, 0.40), (180626.0, 0.41), (240803.0, 0.42)],
    "class_1a_ref": 81390.0,
    "movable_new_cutoff": "2027-01-01",
    "movable_new_months": 12,
}
