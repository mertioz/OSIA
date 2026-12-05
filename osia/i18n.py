#!/usr/bin/env python3
"""OSIA internationalization (i18n) foundation.

A small, dependency-free translation layer for the PC GUI. Strings are
looked up by a stable key via :func:`t`; the active language is read from
``config/settings.json`` (key ``"language"``, default ``"en"``) and can be
changed at runtime with :func:`set_language`.

Usage::

    from osia import i18n
    label = i18n.t("settings.save")          # -> "Save" / "Enregistrer" / …
    title = i18n.t("provider.key_placeholder", name="OpenAI")

Live updates: widgets that display translated text can register a callback
with :func:`add_listener`; every :func:`set_language` call invokes the
listeners so the UI can re-translate itself in place. Remember to
:func:`remove_listener` when a widget is destroyed.

Migration status: the PC GUI popup is fully migrated — every user-facing
string in ``osia/gui/main_popup.py`` and ``osia/gui/dynamic_island.py``
(chat page, conversations panel, model picker, settings sections, the
startup section, and the bottom-nav tooltips) is routed through ``t()``.
Proper nouns (the "OSIA" wordmark, "Kokoro", provider/product names) are
shown verbatim by design.
"""

from typing import Callable

# Supported languages: code -> native display name. English is the default
# and the fallback for any missing key.
LANGUAGES: dict[str, str] = {
    "en": "English",
    "fr": "Français",
    "zh": "中文",
    "ja": "日本語",
    "de": "Deutsch",
    "es": "Español",
}

DEFAULT_LANG = "en"

# ── Translation table ────────────────────────────────────────────────────
# TRANSLATIONS[key][lang] -> string. A missing (key, lang) falls back to the
# English entry, then to the key itself. Use ``{name}``-style placeholders
# and pass them as kwargs to :func:`t`.
TRANSLATIONS: dict[str, dict[str, str]] = {
    "store.updates": {"en": "Get updates in Microsoft Store", "fr": "Mises à jour dans le Microsoft Store", "de": "Updates im Microsoft Store", "es": "Actualizaciones en Microsoft Store", "ja": "Microsoft Store で更新", "zh": "在 Microsoft Store 中更新"},
    "store.report": {"en": "Report inappropriate AI content", "fr": "Signaler un contenu inapproprié généré par l’IA", "de": "Unangemessenen KI-Inhalt melden", "es": "Denunciar contenido de IA inapropiado", "ja": "不適切な AI コンテンツを報告", "zh": "举报不当的 AI 内容"},
    "startup.loading": {"en": "Starting OSIA…", "fr": "Démarrage d’OSIA…", "de": "OSIA startet…", "es": "Iniciando OSIA…", "ja": "OSIA を起動中…", "zh": "正在启动 OSIA…"},
    "settings.cat.permissions": {"en": "Permissions", "fr": "Autorisation", "de": "Berechtigungen", "es": "Permisos", "ja": "権限", "zh": "权限"},
    "permissions.network": {"en": "Local network", "fr": "Réseau local", "de": "Lokales Netzwerk", "es": "Red local", "ja": "ローカルネットワーク", "zh": "本地网络"},
    "permissions.review": {"en": "Review network permission", "fr": "Modifier l’autorisation réseau", "de": "Netzwerkberechtigung ändern", "es": "Revisar permiso de red", "ja": "ネットワーク権限を確認", "zh": "检查网络权限"},
    "permissions.windows": {"en": "Choose Change settings, then allow OSIA on your private network. If OSIA is missing, choose Allow another app and select your OSIA.exe.", "fr": "Choisissez Modifier les paramètres, puis autorisez OSIA sur le réseau privé. Si OSIA est absent, choisissez Autoriser une autre application et sélectionnez votre OSIA.exe."},
    "permissions.mac": {"en": "In Privacy & Security → Local Network, enable OSIA to connect your phone over the local network.", "fr": "Dans Confidentialité et sécurité → Réseau local, activez OSIA pour connecter votre téléphone sur le réseau local."},
    "permissions.linux": {"en": "For direct phone access, allow incoming TCP port 8766 from your private subnet in your firewall settings.", "fr": "Pour connecter votre téléphone en réseau local, autorisez le port TCP entrant 8766 depuis votre sous-réseau privé dans les réglages du pare-feu."},
    "permissions.unavailable": {"en": "Open your system’s network permissions or firewall settings to review access.", "fr": "Ouvrez les autorisations réseau ou le pare-feu de votre système pour modifier cet accès."},
    "grok_api.account_notice": {
        "en": "Connect with an xAI API key. API billing is separate from Grok subscriptions. Grok account login in OSIA is unavailable pending an official method and authorization.",
        "fr": "Connexion par clé API xAI. La facturation API est distincte des abonnements Grok. La connexion au compte Grok dans OSIA reste indisponible, dans l’attente d’une méthode officielle et d’une autorisation.",
        "de": "Mit xAI-API-Schlüssel verbinden. Die API wird getrennt vom Grok-Abo abgerechnet. Die Grok-Kontoanmeldung in OSIA ist bis zu einer offiziellen Methode und Genehmigung nicht verfügbar.",
        "es": "Conecta con una clave API de xAI. La API se factura por separado de Grok. El inicio de sesión de Grok en OSIA no está disponible hasta contar con un método oficial y autorización.",
        "ja": "xAI APIキーで接続します。API料金はGrokのサブスクリプションとは別です。OSIAでのGrokアカウント接続は公式の方法と許可が得られるまで利用できません。",
        "zh": "使用xAI API密钥连接。API与Grok订阅分开计费。OSIA中的Grok账户登录在获得官方方法和授权前不可用。",
    },
    "chatgpt_account.disconnect_failed": {
        "en": "Disconnect failed. The account is still connected; try Disconnect again.",
        "fr": "La déconnexion a échoué. Le compte est encore connecté ; réessayez Déconnecter.",
    },
    "claude_api.billing": {
        "en": "Claude Console API key. Uses Console API billing or credits, including any eligible plan credits. A saved key does not verify access.",
        "fr": "Clé API Claude Console. Utilise la facturation ou les crédits API de la Console, dont ceux inclus dans une offre éligible. Une clé enregistrée ne prouve pas l'accès.",
    },
    "claude_api.workspace": {
        "en": "Workspace ID (if required)",
        "fr": "Identifiant du workspace (si requis)",
    },
    "claude_api.workspace_info": {
        "en": "Required for personal or service account API keys with access to multiple workspaces. Leave empty for a single-workspace key.",
        "fr": "Requis pour les clés personnelles ou de service donnant accès à plusieurs workspaces. Laisser vide pour une clé limitée à un workspace.",
    },
    "settings.cat.updates": {"en": "Updates", "fr": "Mises à jour"},
    "updates.title": {"en": "Updates", "fr": "Mises à jour"},
    "updates.banner": {
        "en": "Update available · {version}",
        "fr": "Mise à jour disponible · {version}",
    },
    "updates.view": {"en": "View", "fr": "Voir"},
    "updates.install": {"en": "Install", "fr": "Installer"},
    "updates.later": {"en": "Later", "fr": "Plus tard"},
    "updates.phase.preparing": {
        "en": "Preparing…",
        "fr": "Préparation…",
    },
    "updates.phase.downloading": {
        "en": "Downloading {percent}% — {received} / {total}",
        "fr": "Téléchargement {percent} % — {received} / {total}",
    },
    "updates.phase.downloading_unknown": {
        "en": "Downloading…",
        "fr": "Téléchargement…",
    },
    "updates.phase.verifying": {
        "en": "Verifying…",
        "fr": "Vérification…",
    },
    "updates.phase.launching": {
        "en": "Launching the update…",
        "fr": "Lancement de la mise à jour…",
    },
    "updates.check": {"en": "Check for updates", "fr": "Rechercher les mises à jour"},
    "updates.retry": {"en": "Retry", "fr": "Réessayer"},
    "updates.none": {"en": "None", "fr": "Aucune"},
    "updates.preview.label": {
        "en": "Receive Preview updates",
        "fr": "Recevoir les mises à jour Preview",
    },
    "updates.preview.mode.stable": {
        "en": "Stable only",
        "fr": "Stable uniquement",
    },
    "updates.preview.mode.enabled": {
        "en": "Stable + Preview",
        "fr": "Stable + Preview",
    },
    "updates.preview.help.stable": {
        "en": "OSIA checks only stable releases.",
        "fr": "OSIA recherche uniquement les versions stables.",
    },
    "updates.preview.help.enabled": {
        "en": "OSIA checks early Preview releases and stable releases.",
        "fr": "OSIA recherche les versions Preview en avance et les versions stables.",
    },
    "updates.preview.confirm_title": {
        "en": "Enable OSIA Preview updates?",
        "fr": "Activer les mises à jour Preview OSIA ?",
    },
    "updates.preview.confirm_text": {
        "en": "Preview releases arrive before stable releases and may contain bugs, regressions, or incomplete behavior. They are intended for users who accept that risk. Stable releases remain eligible, and OSIA never downgrades automatically.\n\nEnable Stable + Preview?",
        "fr": "Les versions Preview arrivent avant les versions stables et peuvent contenir des bugs, des régressions ou des comportements incomplets. Elles s'adressent aux utilisateurs qui acceptent ce risque. Les versions stables restent éligibles et OSIA n'effectue jamais de retour automatique vers une version antérieure.\n\nActiver Stable + Preview ?",
    },
    "updates.installed_summary": {
        "en": "Installed version: {version} · {status}",
        "fr": "Version installée : {version} · {status}",
    },
    "updates.product_beta": {
        "en": "OSIA Desktop {version} — Public Beta",
        "fr": "OSIA Desktop {version} — Bêta publique",
    },
    "updates.version": {"en": "OSIA {version}", "fr": "OSIA {version}"},
    "updates.current": {"en": "Current", "fr": "Actuelle"},
    "updates.current_major": {
        "en": "Current · Major update",
        "fr": "Actuelle · Mise à jour majeure",
    },
    "updates.internal": {"en": "Internal", "fr": "Interne"},
    "updates.available_badge": {"en": "Available", "fr": "Disponible"},
    "updates.major_update": {
        "en": "Major update",
        "fr": "Mise à jour majeure",
    },
    "updates.release_date": {
        "en": "Released {date}",
        "fr": "Publiée le {date}",
    },
    "updates.date_unavailable": {
        "en": "Release date unavailable",
        "fr": "Date de publication indisponible",
    },
    "updates.notes_unavailable": {
        "en": "Release notes are unavailable for this version.",
        "fr": "Les notes de cette version ne sont pas disponibles.",
    },
    "updates.no_newer": {
        "en": "No newer update is available.",
        "fr": "Aucune mise à jour plus récente n’est disponible.",
    },
    "updates.offline_installed_available": {
        "en": "You are offline. Notes for the installed version remain available.",
        "fr": "Vous êtes hors ligne. Les notes de la version installée restent disponibles.",
    },
    "updates.history": {"en": "Version history", "fr": "Historique des versions"},
    "updates.hide_history": {"en": "Hide version history", "fr": "Masquer l’historique"},
    "updates.summary": {
        "en": "Installed: {installed}\nChannel: {channel}\nAvailable: {available}\nStatus: {status}",
        "fr": "Installée : {installed}\nCanal : {channel}\nDisponible : {available}\nÉtat : {status}",
    },
    "updates.internal_unsigned": {
        "en": "Internal preview build; the installer is unsigned.",
        "fr": "Build d’aperçu interne ; l’installateur n’est pas signé.",
    },
    "updates.stable_unsigned": {
        "en": "NotSigned installer: Windows will show Unknown Publisher and may show Microsoft Defender SmartScreen.",
        "fr": "Installateur NotSigned : Windows affichera Éditeur inconnu et peut afficher Microsoft Defender SmartScreen.",
    },
    "updates.unsigned_notice_title": {
        "en": "Windows security notice",
        "fr": "Information de sécurité Windows",
    },
    "updates.error": {
        "en": "Last error: {code}",
        "fr": "Dernière erreur : {code}",
    },
    "updates.error.network": {
        "en": "The download was interrupted. Check the network and retry.",
        "fr": "Le téléchargement a été interrompu. Vérifiez le réseau puis réessayez.",
    },
    "updates.error.disk": {
        "en": "Not enough disk space to download the update.",
        "fr": "Espace disque insuffisant pour télécharger la mise à jour.",
    },
    "updates.error.permission": {
        "en": "Windows denied access to the update file. Check permissions and retry.",
        "fr": "Windows a refusé l’accès au fichier de mise à jour. Vérifiez les autorisations puis réessayez.",
    },
    "updates.error.hash": {
        "en": "The update integrity check failed. Nothing was launched; retry.",
        "fr": "Le contrôle d’intégrité de la mise à jour a échoué. Aucun installateur n’a été lancé ; réessayez.",
    },
    "updates.error.verification": {
        "en": "The downloaded file does not match the expected update. Nothing was launched.",
        "fr": "Le fichier téléchargé ne correspond pas à la mise à jour attendue. Aucun installateur n’a été lancé.",
    },
    "updates.error.launch": {
        "en": "The verified installer could not be launched. Check Windows permissions and retry.",
        "fr": "L’installateur vérifié n’a pas pu être lancé. Vérifiez les autorisations Windows puis réessayez.",
    },
    "updates.error.legacy_unsigned_stable": {
        "en": "This installed updater is too old to install the current unsigned stable release automatically.\n\nUse the official manual in-place update:\n{url}\nVersion: {version}\nSize: {size} bytes\nSHA-256: {sha256}\n\nThe installer is NotSigned. Windows will show Unknown Publisher and may show Microsoft Defender SmartScreen. Keep Windows protections enabled; do not disable them.",
        "fr": "Le programme de mise à jour installé est trop ancien pour installer automatiquement la version stable non signée actuelle.\n\nUtilisez la mise à jour manuelle officielle sur place :\n{url}\nVersion : {version}\nTaille : {size} octets\nSHA-256 : {sha256}\n\nL’installateur est NotSigned. Windows affichera Éditeur inconnu et peut afficher Microsoft Defender SmartScreen. Gardez les protections Windows activées ; ne les désactivez pas.",
    },
    "updates.confirm_title": {"en": "Install OSIA update", "fr": "Installer la mise à jour OSIA"},
    "updates.confirm_text": {
        "en": "The verified {version} installer is ready. OSIA will close and the visible installer will open. Continue?",
        "fr": "L’installateur vérifié {version} est prêt. OSIA va se fermer et l’installateur visible va s’ouvrir. Continuer ?",
    },
    "updates.confirm_unsigned_stable_text": {
        "en": "The official {version} installer was downloaded from download.osia.space and fully verified against the manifest size and SHA-256. It is NotSigned: Windows will show Unknown Publisher and may show Microsoft Defender SmartScreen. OSIA will keep Windows protections enabled. Close OSIA and open the visible installer?",
        "fr": "L’installateur officiel {version} a été téléchargé depuis download.osia.space et entièrement vérifié avec la taille et le SHA-256 du manifeste. Il est NotSigned : Windows affichera Éditeur inconnu et peut afficher Microsoft Defender SmartScreen. OSIA gardera les protections Windows activées. Fermer OSIA et ouvrir l’installateur visible ?",
    },
    "updates.status.disabled": {"en": "Disabled in source mode", "fr": "Désactivée en mode source"},
    "updates.status.idle": {"en": "Ready", "fr": "Prête"},
    "updates.status.checking": {"en": "Checking", "fr": "Recherche"},
    "updates.status.offline": {"en": "Offline", "fr": "Hors ligne"},
    "updates.status.no_update": {"en": "Up to date", "fr": "À jour"},
    "updates.status.paused": {"en": "Channel paused", "fr": "Canal en pause"},
    "updates.status.available": {"en": "Available", "fr": "Disponible"},
    "updates.status.preparing": {"en": "Preparing", "fr": "Préparation"},
    "updates.status.downloading": {"en": "Downloading", "fr": "Téléchargement"},
    "updates.status.verifying": {"en": "Verifying", "fr": "Vérification"},
    "updates.status.launching": {"en": "Launching", "fr": "Lancement"},
    "updates.status.failed": {"en": "Retry required", "fr": "Nouvel essai requis"},
    "updates.status.ready": {"en": "Verified and ready", "fr": "Vérifiée et prête"},
    "updates.status.error": {"en": "Retry required", "fr": "Nouvel essai requis"},
    "updates.status.pending": {"en": "Installer launching", "fr": "Lancement de l’installateur"},
    "settings.cat.legal": {"en": "Legal", "fr": "Légal"},
    "settings.cat.donation": {"en": "Donation", "fr": "Don"},
    "settings.donation_title": {"en": "Support OSIA", "fr": "Soutenir OSIA"},
    "settings.donation_desc": {
        "en": "Donations are optional. Your support helps fund OSIA’s development and infrastructure.",
        "fr": "Faire un don est facultatif. Votre soutien aide à financer le développement d’OSIA et son infrastructure.",
    },
    "settings.donation_button": {
        "en": "Open the donation page",
        "fr": "Ouvrir la page de don",
    },
    "settings.legal": {"en": "Legal and privacy", "fr": "Informations légales"},
    "settings.legal_sub": {
        "en": "Official documents on the OSIA website",
        "fr": "Documents officiels sur le site OSIA",
    },
    "settings.legal_desc": {
        "en": "Links open in your default browser.",
        "fr": "Les liens s’ouvrent dans votre navigateur par défaut.",
    },
    "legal.terms_version": {"en": "Terms: {version}", "fr": "Conditions : {version}"},
    "legal.privacy_version": {"en": "Privacy: {version}", "fr": "Confidentialité : {version}"},
    "legal.updated_date": {
        "en": "Last updated: {date}",
        "fr": "Dernière mise à jour : {date}",
    },
    "legal.contact": {"en": "Public contact: {email}", "fr": "Contact public : {email}"},
    "legal.governing_law": {
        "en": "French law applies, subject to mandatory consumer protections",
        "fr": "Le droit français s’applique, sous réserve des protections impératives des consommateurs",
    },
    "legal.open_terms": {"en": "Terms of Service", "fr": "Conditions d’utilisation"},
    "legal.open_privacy": {"en": "Privacy Policy", "fr": "Politique de confidentialité"},
    "legal.open_notice": {"en": "Legal Notice", "fr": "Mentions légales"},
    "legal.gate_title": {"en": "Before continuing", "fr": "Avant de continuer"},
    "legal.gate_desc": {
        "en": "Read the Terms and Privacy Policy. Accepting the Terms does not turn every privacy processing operation into consent.",
        "fr": "Lisez les Conditions et la Politique de confidentialité. Accepter les Conditions ne transforme pas chaque traitement en consentement.",
    },
    "legal.accept_terms": {
        "en": "I accept Terms version {version}",
        "fr": "J’accepte les Conditions version {version}",
    },
    # Managed ChatGPT account provider (WOR-113).
    "chatgpt_account.title": {
        "en": "ChatGPT", "fr": "ChatGPT", "zh": "ChatGPT",
        "ja": "ChatGPT", "de": "ChatGPT", "es": "ChatGPT",
    },
    "chatgpt_account.info_accessible": {
        "en": "ChatGPT provider information",
        "fr": "Informations sur le fournisseur ChatGPT",
        "zh": "ChatGPT 提供商信息",
        "ja": "ChatGPT プロバイダー情報",
        "de": "Informationen zum ChatGPT-Anbieter",
        "es": "Información del proveedor ChatGPT",
    },
    "chatgpt_account.info_tooltip": {
        "en": "Cloud provider: prompts and responses are processed by OpenAI.\nOSIA does not automatically attach local files; local-model privacy guarantees do not apply.\nChatGPT models can be selected and used like other providers; API providers remain separately available.",
        "fr": "Fournisseur cloud : les messages et réponses sont traités par OpenAI.\nOSIA ne joint pas automatiquement de fichiers locaux ; les garanties de confidentialité des modèles locaux ne s'appliquent pas.\nLes modèles ChatGPT peuvent être sélectionnés et utilisés comme ceux des autres fournisseurs ; les fournisseurs API restent disponibles séparément.",
        "zh": "云端提供商：提示和回复由 OpenAI 处理。\nOSIA 不会自动附加本地文件；本地模型的隐私保证不适用。\nChatGPT 模型可像其他提供商的模型一样选择和使用；API 提供商仍可单独使用。",
        "ja": "クラウドプロバイダー：プロンプトと応答は OpenAI によって処理されます。\nOSIA はローカルファイルを自動添付しません。ローカルモデルのプライバシー保証は適用されません。\nChatGPT モデルは他のプロバイダーと同様に選択して使用でき、API プロバイダーも個別に利用できます。",
        "de": "Cloud-Anbieter: Prompts und Antworten werden von OpenAI verarbeitet.\nOSIA hängt lokale Dateien nicht automatisch an; die Datenschutzgarantien lokaler Modelle gelten nicht.\nChatGPT-Modelle können wie Modelle anderer Anbieter ausgewählt und verwendet werden; API-Anbieter bleiben separat verfügbar.",
        "es": "Proveedor en la nube: OpenAI procesa los mensajes y las respuestas.\nOSIA no adjunta archivos locales automáticamente; no se aplican las garantías de privacidad de los modelos locales.\nLos modelos de ChatGPT se pueden seleccionar y usar como los de otros proveedores; los proveedores API siguen disponibles por separado.",
    },
    "chatgpt_account.disclosure": {
        "en": "Cloud provider: prompts and responses sent through ChatGPT are processed by OpenAI. OSIA does not automatically attach local files; local-model privacy guarantees do not apply. ChatGPT models are selected and used like models from other providers; API providers remain separately available.",
        "fr": "Fournisseur cloud : les messages et réponses envoyés via ChatGPT sont traités par OpenAI. OSIA ne joint pas automatiquement de fichiers locaux ; les garanties de confidentialité des modèles locaux ne s'appliquent pas. Les modèles ChatGPT sont sélectionnés et utilisés comme ceux des autres fournisseurs ; les fournisseurs API restent disponibles séparément.",
        "zh": "云端提供商：通过 ChatGPT 发送的提示和回复由 OpenAI 处理。OSIA 不会自动附加本地文件；本地模型的隐私保证不适用。ChatGPT 模型的选择和使用方式与其他提供商的模型相同；API 提供商仍可单独使用。",
        "ja": "クラウドプロバイダー：ChatGPT 経由のプロンプトと応答は OpenAI によって処理されます。OSIA はローカルファイルを自動添付しません。ローカルモデルのプライバシー保証は適用されません。ChatGPT モデルは他のプロバイダーのモデルと同様に選択して使用でき、API プロバイダーも個別に利用できます。",
        "de": "Cloud-Anbieter: Über ChatGPT gesendete Prompts und Antworten werden von OpenAI verarbeitet. OSIA hängt keine lokalen Dateien automatisch an; die Datenschutzgarantien lokaler Modelle gelten nicht. ChatGPT-Modelle werden wie Modelle anderer Anbieter ausgewählt und verwendet; API-Anbieter bleiben separat verfügbar.",
        "es": "Proveedor en la nube: OpenAI procesa los mensajes y respuestas enviados mediante ChatGPT. OSIA no adjunta archivos locales automáticamente; no se aplican las garantías de privacidad de los modelos locales. Los modelos de ChatGPT se seleccionan y usan como los de otros proveedores; los proveedores API siguen disponibles por separado.",
    },
    "chatgpt_account.checking": {"en": "Checking Codex…", "fr": "Vérification de Codex…"},
    "chatgpt_account.disconnected": {"en": "Not connected", "fr": "Non connecté"},
    "chatgpt_account.connecting": {"en": "Connecting to ChatGPT…", "fr": "Connexion en cours…"},
    "chatgpt_account.waiting": {"en": "Waiting for validation…", "fr": "En attente de validation…"},
    "chatgpt_account.connected": {"en": "Connected", "fr": "Connecté"},
    "chatgpt_account.runtime_missing": {"en": "OSIA's managed Codex runtime is missing. APIs continue to work normally.", "fr": "Le runtime Codex géré par OSIA est absent. Les API continuent de fonctionner normalement."},
    "chatgpt_account.runtime_incompatible": {"en": "This Codex version is incompatible. APIs continue to work normally.", "fr": "Cette version de Codex est incompatible. Les API continuent de fonctionner normalement."},
    "chatgpt_account.runtime_start_failed": {"en": "OSIA could not start its managed Codex runtime.", "fr": "OSIA n'a pas pu démarrer son runtime Codex géré."},
    "chatgpt_account.browser_failed": {"en": "OSIA could not open the sign-in browser.", "fr": "OSIA n'a pas pu ouvrir le navigateur de connexion."},
    "chatgpt_account.login_failed": {"en": "Connection failed", "fr": "Échec de connexion"},
    "chatgpt_account.isolation_error": {"en": "The isolated Codex configuration is not clean, so the account provider is disabled.", "fr": "La configuration Codex isolée n'est pas saine ; le fournisseur de compte est désactivé."},
    "chatgpt_account.error": {"en": "ChatGPT account is temporarily unavailable. APIs remain available.", "fr": "Le compte ChatGPT est temporairement indisponible. Les API restent disponibles."},
    "chatgpt_account.request_rejected": {
        "en": "ERROR: ChatGPT could not start this request. Please retry; API providers remain available.",
        "fr": "ERROR: ChatGPT n'a pas pu démarrer cette requête. Réessayez ; les fournisseurs API restent disponibles.",
        "zh": "ERROR: ChatGPT 无法启动此请求。请重试；API 提供商仍然可用。",
        "ja": "ERROR: ChatGPT はこのリクエストを開始できませんでした。再試行してください。API プロバイダーは引き続き利用できます。",
        "de": "ERROR: ChatGPT konnte diese Anfrage nicht starten. Bitte erneut versuchen; API-Anbieter bleiben verfügbar.",
        "es": "ERROR: ChatGPT no pudo iniciar esta solicitud. Inténtalo de nuevo; los proveedores de API siguen disponibles.",
    },
    "chatgpt_account.native_action_refused": {
        "en": "OSIA couldn’t safely translate the action requested by ChatGPT. No action was performed. An alternative workflow supported by OSIA may be available.",
        "fr": "OSIA n’a pas pu traduire en toute sécurité l’action demandée par ChatGPT. Aucune action n’a été effectuée. Une méthode alternative prise en charge par OSIA peut être disponible.",
        "zh": "OSIA 无法安全转换 ChatGPT 请求的操作。未执行任何操作。OSIA 可能支持其他处理方式。",
        "ja": "ChatGPT が要求した操作を OSIA が安全に変換できなかったため、操作は実行されませんでした。OSIA が対応する別の方法を利用できる場合があります。",
        "de": "OSIA konnte die von ChatGPT angeforderte Aktion nicht sicher übertragen. Es wurde keine Aktion ausgeführt. Möglicherweise ist ein anderer von OSIA unterstützter Ablauf verfügbar.",
        "es": "OSIA no pudo traducir de forma segura la acción solicitada por ChatGPT. No se realizó ninguna acción. Puede que exista un método alternativo compatible con OSIA.",
    },
    "chatgpt_account.connect": {"en": "Connect with ChatGPT", "fr": "Se connecter avec ChatGPT"},
    "chatgpt_account.cancel": {"en": "Cancel", "fr": "Annuler"},
    "chatgpt_account.disconnect": {"en": "Disconnect", "fr": "Déconnecter"},
    "chatgpt_account.retry": {"en": "Retry", "fr": "Réessayer"},
    "chatgpt_account.model": {"en": "Account model", "fr": "Modèle du compte"},
    "chatgpt_account.usage": {"en": "Usage: {percent}%", "fr": "Utilisation : {percent} %"},
    "chatgpt_account.quota_remaining": {
        "en": "{label}: {percent}% remaining",
        "fr": "{label} : {percent} % restants",
    },
    "chatgpt_account.quota_weekly": {"en": "Weekly", "fr": "Hebdo"},
    "chatgpt_account.reasoning": {"en": "Reasoning", "fr": "Raisonnement"},
    # — Provider configuration card —
    "provider.key_placeholder": {
        "en": "{name} API key",
        "fr": "Clé API {name}",
        "zh": "{name} API 密钥",
        "ja": "{name} API キー",
        "de": "{name} API-Schlüssel",
        "es": "Clave API de {name}",
    },
    "provider.save": {
        "en": "Save",
        "fr": "Enregistrer",
        "zh": "保存",
        "ja": "保存",
        "de": "Speichern",
        "es": "Guardar",
    },
    "provider.saved": {
        "en": "Saved ✓",
        "fr": "Enregistré ✓",
        "zh": "已保存 ✓",
        "ja": "保存しました ✓",
        "de": "Gespeichert ✓",
        "es": "Guardado ✓",
    },
    "provider.get_key": {
        "en": "Get API key",
        "fr": "Configurer une clé API",
        "zh": "获取 API 密钥",
        "ja": "API キーを取得",
        "de": "API-Schlüssel erhalten",
        "es": "Obtener clave API",
    },
    "provider.browse": {
        "en": "Browse",
        "fr": "Naviguer",
        "zh": "打开",
        "ja": "開く",
        "de": "Öffnen",
        "es": "Abrir",
    },
    "provider.no_key_required": {
        "en": "No key required",
        "fr": "Aucune clé requise",
        "zh": "无需密钥",
        "ja": "キー不要",
        "de": "Kein Schlüssel erforderlich",
        "es": "No se requiere clave",
    },
    # — Free-tier info badges (model panel grid + settings provider cards) —
    "google_freetier_info": {
        "en": "Google offers a free tier of 1500 req/day. ⚠️ In free mode, your "
              "data may be used by Google for model training. Enable billing "
              "for full privacy (paid, but private).",
        "fr": "Google offre un niveau gratuit de 1500 req/jour. ⚠️ En mode "
              "gratuit, vos données peuvent être utilisées par Google pour "
              "entraîner ses modèles. Activez la facturation pour une "
              "confidentialité totale (payant, mais privé).",
        "zh": "Google 提供每天 1500 次请求的免费额度。⚠️ 在免费模式下，您的数据"
              "可能被 Google 用于模型训练。启用计费以获得完全隐私（付费，但私密）。",
        "ja": "Google は1日1500リクエストの無料枠を提供しています。⚠️ 無料モード"
              "では、データが Google のモデル学習に使用される場合があります。完全な"
              "プライバシーのためには課金を有効にしてください（有料ですが、プライベートです）。",
        "de": "Google bietet ein kostenloses Kontingent von 1500 Anfragen/Tag. "
              "⚠️ Im kostenlosen Modus können Ihre Daten von Google für das "
              "Modelltraining verwendet werden. Aktivieren Sie die Abrechnung "
              "für vollständige Privatsphäre (kostenpflichtig, aber privat).",
        "es": "Google ofrece un nivel gratuito de 1500 solicitudes/día. ⚠️ En "
              "modo gratuito, Google puede usar tus datos para entrenar sus "
              "modelos. Activa la facturación para privacidad total (de pago, "
              "pero privado).",
    },
    "groq_freetier_info": {
        "en": "Groq offers a free tier with generous rate limits, ideal for "
              "testing. Limits are lower than paid usage.",
        "fr": "Groq offre un niveau gratuit avec des limites de débit "
              "généreuses, idéal pour tester. Les limites sont inférieures à "
              "celles de l'usage payant.",
        "zh": "Groq 提供速率限制宽松的免费额度，非常适合测试。其限制低于付费使用。",
        "ja": "Groq は寛大なレート制限の無料枠を提供しており、テストに最適です。"
              "制限は有料利用よりも低くなっています。",
        "de": "Groq bietet ein kostenloses Kontingent mit großzügigen "
              "Ratenlimits, ideal zum Testen. Die Limits sind niedriger als bei "
              "kostenpflichtiger Nutzung.",
        "es": "Groq ofrece un nivel gratuito con límites de uso generosos, "
              "ideal para pruebas. Los límites son inferiores a los del uso de "
              "pago.",
    },
    # — Conversations panel —
    "conversations.empty": {
        "en": "No conversations",
        "fr": "Aucune conversation",
        "zh": "暂无对话",
        "ja": "会話はありません",
        "de": "Keine Unterhaltungen",
        "es": "No hay conversaciones",
    },
    # — Language selector (part of the foundation) —
    "settings.language": {
        "en": "Language",
        "fr": "Langue",
        "zh": "语言",
        "ja": "言語",
        "de": "Sprache",
        "es": "Idioma",
    },
    "settings.language_sub": {
        "en": "Interface language.",
        "fr": "Langue de l'interface.",
        "zh": "界面语言。",
        "ja": "インターフェースの言語。",
        "de": "Sprache der Oberfläche.",
        "es": "Idioma de la interfaz.",
    },
    "settings.language_desc": {
        "en": "Sets the language of every menu and spoken reply, plus how clocks are shown. Pick your language and time format — the interface updates instantly.",
        "fr": "Définit la langue de tous les menus et des réponses vocales, ainsi que l'affichage de l'heure. Choisissez votre langue et votre format horaire — l'interface se met à jour aussitôt.",
        "zh": "设置所有菜单和语音回复的语言，以及时间的显示方式。选择您的语言和时间格式 — 界面会立即更新。",
        "ja": "すべてのメニューと音声応答の言語、および時刻の表示方法を設定します。言語と時刻形式を選ぶと、インターフェースが即座に更新されます。",
        "de": "Legt die Sprache aller Menüs und gesprochenen Antworten sowie die Uhrzeitanzeige fest. Wählen Sie Ihre Sprache und Ihr Zeitformat — die Oberfläche wird sofort aktualisiert.",
        "es": "Define el idioma de todos los menús y las respuestas habladas, además de cómo se muestra la hora. Elige tu idioma y formato de hora — la interfaz se actualiza al instante.",
    },
    "settings.time_format": {
        "en": "Time format",
        "fr": "Format de l'heure",
        "zh": "时间格式",
        "ja": "時刻の形式",
        "de": "Zeitformat",
        "es": "Formato de hora",
    },
    "settings.time_format_24h": {
        "en": "24-hour (14:30)",
        "fr": "24 heures (14:30)",
        "zh": "24 小时制（14:30）",
        "ja": "24時間表示（14:30）",
        "de": "24-Stunden (14:30)",
        "es": "24 horas (14:30)",
    },
    "settings.time_format_12h": {
        "en": "12-hour (2:30 PM)",
        "fr": "12 heures (2:30 PM)",
        "zh": "12 小时制（2:30 PM）",
        "ja": "12時間表示（2:30 PM）",
        "de": "12-Stunden (2:30 PM)",
        "es": "12 horas (2:30 PM)",
    },
    # — Section 1: AI providers (text / chat models) —
    "settings.ai_providers": {
        "en": "AI Providers",
        "fr": "Fournisseurs IA",
        "zh": "AI 提供商",
        "ja": "AI プロバイダー",
        "de": "KI-Anbieter",
        "es": "Proveedores de IA",
    },
    "settings.ai_providers_sub": {
        "en": "API keys for text & chat models.",
        "fr": "Clés API pour les modèles de texte et de chat.",
        "zh": "用于文本和聊天模型的 API 密钥。",
        "ja": "テキスト・チャットモデル用の API キー。",
        "de": "API-Schlüssel für Text- und Chat-Modelle.",
        "es": "Claves API para modelos de texto y chat.",
    },
    "settings.ai_providers_desc": {
        "en": "These models power OSIA's conversation, reasoning, tools, and image input when the selected model supports it. Choose your provider and paste its API key.",
        "fr": "Ces modèles alimentent la conversation, le raisonnement, les outils et les images lorsque le modèle sélectionné les prend en charge. Choisissez votre fournisseur et collez sa clé API.",
        "zh": "这些模型为 OSIA 的对话、推理、工具使用以及所选模型支持时的图像输入提供能力。请选择提供商并粘贴 API 密钥。",
        "ja": "OSIA の会話、推論、ツール利用、および選択モデルが対応する場合の画像入力を支えるモデルです。プロバイダーを選び、API キーを貼り付けてください。",
        "de": "Diese Modelle treiben OSIAs Konversation, Schlussfolgern, Werkzeugnutzung und – sofern unterstützt – Bildeingaben an. Wählen Sie Ihren Anbieter und fügen Sie dessen API-Schlüssel ein.",
        "es": "Estos modelos impulsan la conversación, el razonamiento, las herramientas y, si el modelo elegido lo admite, la entrada de imágenes. Elige tu proveedor y pega su clave API.",
    },
    # — Section 2: voice providers (text-to-speech) —
    "settings.voice_providers": {
        "en": "Voice Providers",
        "fr": "Fournisseurs vocaux",
        "zh": "语音提供商",
        "ja": "音声プロバイダー",
        "de": "Sprachanbieter",
        "es": "Proveedores de voz",
    },
    "settings.voice_providers_sub": {
        "en": "Text-to-speech — how OSIA speaks.",
        "fr": "Synthèse vocale — comment OSIA parle.",
        "zh": "文字转语音 — OSIA 的发声方式。",
        "ja": "テキスト読み上げ — OSIA の話し方。",
        "de": "Sprachausgabe — wie OSIA spricht.",
        "es": "Texto a voz — cómo habla OSIA.",
    },
    "settings.voice_providers_desc": {
        "en": "This controls the voice OSIA uses to speak back to you. Local (Kokoro) is free, private, and needs no key; OpenAI and Google offer more natural cloud voices but require an API key.",
        "fr": "Ceci contrôle la voix qu'OSIA utilise pour vous répondre. Local (Kokoro) est gratuit, confidentiel et ne nécessite aucune clé ; OpenAI et Google proposent des voix cloud plus naturelles mais demandent une clé API.",
        "zh": "这里控制 OSIA 回复时使用的语音。本地 (Kokoro) 免费、私密且无需密钥；OpenAI 和 Google 提供更自然的云端语音，但需要 API 密钥。",
        "ja": "OSIA が返答に使う音声を選びます。ローカル (Kokoro) は無料でプライベート、キーも不要です。OpenAI と Google はより自然なクラウド音声を提供しますが、API キーが必要です。",
        "de": "Hier legen Sie die Stimme fest, mit der OSIA antwortet. Lokal (Kokoro) ist kostenlos, privat und benötigt keinen Schlüssel; OpenAI und Google bieten natürlichere Cloud-Stimmen, erfordern aber einen API-Schlüssel.",
        "es": "Esto controla la voz que OSIA usa para responderte. Local (Kokoro) es gratis, privada y no necesita clave; OpenAI y Google ofrecen voces en la nube más naturales pero requieren una clave API.",
    },
    "settings.desktop_speech_enabled": {
        "en": "Spoken replies on this PC",
        "fr": "Réponses parlées sur ce PC",
        "zh": "在此电脑上朗读回复",
        "ja": "この PC で返答を読み上げる",
        "de": "Gesprochene Antworten auf diesem PC",
        "es": "Respuestas habladas en este PC",
    },
    "settings.desktop_speech_hint": {
        "en": "Turn off to stop speech immediately and keep text replies. The wake sound stays active.",
        "fr": "Désactivez pour couper immédiatement la voix et garder les réponses écrites. Le son de réveil reste actif.",
        "zh": "关闭可立即停止朗读并保留文字回复。唤醒提示音仍然启用。",
        "ja": "オフにすると読み上げをすぐに停止し、テキストの返答を続けます。起動音は鳴ります。",
        "de": "Ausschalten stoppt die Sprachausgabe sofort; Textantworten bleiben erhalten. Der Weckton bleibt aktiv.",
        "es": "Desactiva para detener la voz al instante y conservar las respuestas escritas. El sonido de activación sigue activo.",
    },
    "tts.local_option": {
        "en": "Local (Kokoro)",
        "fr": "Local (Kokoro)",
        "zh": "本地 (Kokoro)",
        "ja": "ローカル (Kokoro)",
        "de": "Lokal (Kokoro)",
        "es": "Local (Kokoro)",
    },
    "tts.kokoro_desc": {
        "en": "Local · free · no key required",
        "fr": "Local · gratuit · aucune clé requise",
        "zh": "本地 · 免费 · 无需密钥",
        "ja": "ローカル · 無料 · キー不要",
        "de": "Lokal · kostenlos · kein Schlüssel nötig",
        "es": "Local · gratis · sin clave",
    },
    # — Section 3: Whisper providers (speech-to-text) —
    "settings.whisper_providers": {
        "en": "Whisper Providers",
        "fr": "Fournisseurs Whisper",
        "zh": "Whisper 提供商",
        "ja": "Whisper プロバイダー",
        "de": "Whisper-Anbieter",
        "es": "Proveedores Whisper",
    },
    "settings.whisper_providers_sub": {
        "en": "Speech-to-text — microphone transcription.",
        "fr": "Reconnaissance vocale — transcription du micro.",
        "zh": "语音转文字 — 麦克风转录。",
        "ja": "音声認識 — マイクの文字起こし。",
        "de": "Spracherkennung — Mikrofon-Transkription.",
        "es": "Voz a texto — transcripción del micrófono.",
    },
    "settings.whisper_providers_desc": {
        "en": "This decides how OSIA turns your speech into text. Local runs free and offline; Groq is faster in the cloud but needs its key — set a fallback so transcription keeps working if one fails.",
        "fr": "Ceci détermine comment OSIA transforme votre parole en texte. Local fonctionne gratuitement et hors ligne ; Groq est plus rapide dans le cloud mais nécessite sa clé — définissez un secours pour que la transcription continue si l'un échoue.",
        "zh": "这里决定 OSIA 如何将您的语音转换为文字。本地免费且可离线运行；Groq 在云端速度更快但需要密钥 — 设置备用提供商以便其中一个失败时转录能继续进行。",
        "ja": "OSIA が音声をどのように文字へ変換するかを決めます。ローカルは無料でオフラインでも動作し、Groq はクラウドで高速ですがキーが必要です。どちらかが失敗しても文字起こしが続くよう、フォールバックを設定してください。",
        "de": "Hier wird festgelegt, wie OSIA Ihre Sprache in Text umwandelt. Lokal läuft kostenlos und offline; Groq ist in der Cloud schneller, benötigt aber seinen Schlüssel — legen Sie ein Ausweichsystem fest, damit die Transkription weiterläuft, wenn einer ausfällt.",
        "es": "Esto decide cómo OSIA convierte tu voz en texto. Local funciona gratis y sin conexión; Groq es más rápido en la nube pero necesita su clave — define un respaldo para que la transcripción siga funcionando si uno falla.",
    },
    "stt.local_name": {
        "en": "faster-whisper (local)",
        "fr": "faster-whisper (local)",
        "zh": "faster-whisper（本地）",
        "ja": "faster-whisper（ローカル）",
        "de": "faster-whisper (lokal)",
        "es": "faster-whisper (local)",
    },
    "stt.groq_name": {
        "en": "Groq Whisper",
        "fr": "Groq Whisper",
        "zh": "Groq Whisper",
        "ja": "Groq Whisper",
        "de": "Groq Whisper",
        "es": "Groq Whisper",
    },
    "stt.groq_hint": {
        "en": "Uses your Groq API key (set in AI Providers).",
        "fr": "Utilise votre clé API Groq (définie dans Fournisseurs IA).",
        "zh": "使用您的 Groq API 密钥（在 AI 提供商中设置）。",
        "ja": "Groq API キーを使用します（AI プロバイダーで設定）。",
        "de": "Verwendet Ihren Groq-API-Schlüssel (in KI-Anbieter festgelegt).",
        "es": "Usa tu clave API de Groq (configurada en Proveedores de IA).",
    },
    "stt.model_not_downloaded": {
        "en": "{name} (not downloaded)",
        "fr": "{name} (non téléchargé)",
        "zh": "{name}（未下载）",
        "ja": "{name}（未ダウンロード）",
        "de": "{name} (nicht heruntergeladen)",
        "es": "{name} (no descargado)",
    },
    "settings.fallback_provider": {
        "en": "Fallback provider",
        "fr": "Fournisseur de secours",
        "zh": "备用提供商",
        "ja": "フォールバックプロバイダー",
        "de": "Ausweich-Anbieter",
        "es": "Proveedor de respaldo",
    },
    "stt.fallback_none": {
        "en": "None",
        "fr": "Aucun",
        "zh": "无",
        "ja": "なし",
        "de": "Keine",
        "es": "Ninguno",
    },
    # — Shared field labels (provider / voice / model selectors) —
    "settings.active_provider": {
        "en": "Active provider",
        "fr": "Fournisseur actif",
        "zh": "当前提供商",
        "ja": "使用中のプロバイダー",
        "de": "Aktiver Anbieter",
        "es": "Proveedor activo",
    },
    "settings.choose_provider": {
        "en": "Choose provider",
        "fr": "Choisir un fournisseur",
        "zh": "选择提供商",
        "ja": "プロバイダーを選択",
        "de": "Anbieter wählen",
        "es": "Elegir proveedor",
    },
    "settings.voice": {
        "en": "Voice",
        "fr": "Voix",
        "zh": "声音",
        "ja": "音声",
        "de": "Stimme",
        "es": "Voz",
    },
    "settings.model": {
        "en": "Model",
        "fr": "Modèle",
        "zh": "模型",
        "ja": "モデル",
        "de": "Modell",
        "es": "Modelo",
    },
    # — Mobile connection (pairing token) —
    "settings.mobile": {
        "en": "Mobile Connection",
        "fr": "Connexion mobile",
        "zh": "移动设备连接",
        "ja": "モバイル接続",
        "de": "Mobile Verbindung",
        "es": "Conexión móvil",
    },
    "settings.mobile_sub": {
        "en": "Pairing token for the OSIA mobile app.",
        "fr": "Jeton d'appairage pour l'application mobile OSIA.",
        "zh": "OSIA 移动应用的配对令牌。",
        "ja": "OSIA モバイルアプリのペアリングトークン。",
        "de": "Kopplungstoken für die OSIA-Mobil-App.",
        "es": "Token de emparejamiento para la app móvil OSIA.",
    },
    "settings.mobile_desc": {
        "en": "This token pairs the OSIA mobile app with this computer so you can talk to OSIA from your phone. Treat it like a password; tap Show to pair, or Regenerate to revoke it everywhere if it may have leaked.",
        "fr": "Ce jeton associe l'application mobile OSIA à cet ordinateur pour que vous puissiez parler à OSIA depuis votre téléphone. Traitez-le comme un mot de passe ; appuyez sur Afficher pour l'appairer, ou sur Régénérer pour le révoquer partout s'il a pu être compromis.",
        "zh": "此令牌将 OSIA 移动应用与这台电脑配对，让您可以通过手机与 OSIA 对话。请像对待密码一样对待它；点击「显示」进行配对，或点击「重新生成」以在可能泄露时在所有设备上吊销它。",
        "ja": "このトークンは OSIA モバイルアプリをこのコンピューターと連携させ、スマートフォンから OSIA と話せるようにします。パスワードのように扱ってください。「表示」をタップしてペアリングし、漏えいの恐れがある場合は「再生成」ですべての端末から無効化できます。",
        "de": "Dieses Token koppelt die OSIA-Mobil-App mit diesem Computer, damit Sie vom Telefon aus mit OSIA sprechen können. Behandeln Sie es wie ein Passwort; tippen Sie auf Anzeigen zum Koppeln oder auf Neu generieren, um es überall zu widerrufen, falls es durchgesickert sein könnte.",
        "es": "Este token vincula la app móvil de OSIA con esta computadora para que puedas hablar con OSIA desde tu teléfono. Trátalo como una contraseña; toca Mostrar para emparejar, o Regenerar para revocarlo en todas partes si pudo filtrarse.",
    },
    "settings.mobile_token": {
        "en": "Token",
        "fr": "Jeton",
        "zh": "令牌",
        "ja": "トークン",
        "de": "Token",
        "es": "Token",
    },
    "settings.show": {
        "en": "Show",
        "fr": "Afficher",
        "zh": "显示",
        "ja": "表示",
        "de": "Anzeigen",
        "es": "Mostrar",
    },
    "settings.show_qr": {
        "en": "Show QR code",
        "fr": "Afficher le code QR",
        "zh": "显示二维码",
        "ja": "QR コードを表示",
        "de": "QR-Code anzeigen",
        "es": "Mostrar código QR",
    },
    "settings.qr_title": {
        "en": "Pair with OSIA Mobile",
        "fr": "Associer OSIA Mobile",
        "zh": "与 OSIA Mobile 配对",
        "ja": "OSIA Mobile とペアリング",
        "de": "Mit OSIA Mobile koppeln",
        "es": "Emparejar con OSIA Mobile",
    },
    "settings.qr_help": {
        "en": "Open OSIA Mobile and scan this code. It contains only the active pairing token.",
        "fr": "Ouvrez OSIA Mobile et scannez ce code. Il contient uniquement le jeton d’appairage actif.",
        "zh": "打开 OSIA Mobile 并扫描此二维码。它仅包含当前有效的配对令牌。",
        "ja": "OSIA Mobile を開いてこのコードをスキャンしてください。現在有効なペアリングトークンのみが含まれます。",
        "de": "Öffnen Sie OSIA Mobile und scannen Sie diesen Code. Er enthält nur das aktive Kopplungstoken.",
        "es": "Abre OSIA Mobile y escanea este código. Solo contiene el token de emparejamiento activo.",
    },
    "settings.qr_inactive": {
        "en": "This QR code is no longer active. Close it and show the current code.",
        "fr": "Ce code QR n’est plus actif. Fermez-le et affichez le code actuel.",
        "zh": "此二维码已失效。请关闭并显示当前二维码。",
        "ja": "この QR コードは無効です。閉じて現在のコードを表示してください。",
        "de": "Dieser QR-Code ist nicht mehr aktiv. Schließen Sie ihn und zeigen Sie den aktuellen Code an.",
        "es": "Este código QR ya no está activo. Ciérralo y muestra el código actual.",
    },
    "settings.regenerate": {
        "en": "Regenerate",
        "fr": "Régénérer",
        "zh": "重新生成",
        "ja": "再生成",
        "de": "Neu generieren",
        "es": "Regenerar",
    },
    "settings.close": {
        "en": "Close",
        "fr": "Fermer",
        "zh": "关闭",
        "ja": "閉じる",
        "de": "Schließen",
        "es": "Cerrar",
    },
    "settings.copy": {
        "en": "Copy",
        "fr": "Copier",
        "zh": "复制",
        "ja": "コピー",
        "de": "Kopieren",
        "es": "Copiar",
    },
    "settings.copied": {
        "en": "Copied ✓",
        "fr": "Copié ✓",
        "zh": "已复制 ✓",
        "ja": "コピーしました ✓",
        "de": "Kopiert ✓",
        "es": "Copiado ✓",
    },
    "settings.mobile_token_warning": {
        "en": "Regenerating disconnects the mobile app — you'll need to reconnect.",
        "fr": "Régénérer déconnecte l'app mobile — vous devrez vous reconnecter.",
        "zh": "重新生成会断开移动应用 — 您需要重新连接。",
        "ja": "再生成するとモバイルアプリが切断されます — 再接続が必要です。",
        "de": "Das Neugenerieren trennt die Mobil-App — Sie müssen sich erneut verbinden.",
        "es": "Regenerar desconecta la app móvil — tendrás que volver a conectar.",
    },
    "settings.mobile_token_current": {
        "en": "Mobile token",
        "fr": "Jeton mobile",
        "zh": "移动设备令牌",
        "ja": "モバイルトークン",
        "de": "Mobile-Token",
        "es": "Token móvil",
    },
    "settings.mobile_token_new": {
        "en": "New token generated",
        "fr": "Nouveau jeton généré",
        "zh": "已生成新令牌",
        "ja": "新しいトークンを生成しました",
        "de": "Neuer Token generiert",
        "es": "Nuevo token generado",
    },
    # — AI Task Hierarchy (Bloc 3) —
    "settings.ai_hierarchy": {
        "en": "AI Task Hierarchy",
        "fr": "Hiérarchie des tâches IA",
        "zh": "AI 任务层级",
        "ja": "AI タスク階層",
        "de": "KI-Aufgabenhierarchie",
        "es": "Jerarquía de tareas IA",
    },
    "settings.ai_hierarchy_sub": {
        "en": "OSIA chooses the first available model in the task’s list.",
        "fr": "OSIA choisit le premier modèle disponible dans la liste de la tâche.",
        "zh": "OSIA 选择对应任务列表中第一个可用的模型。",
        "ja": "OSIA はタスクに対応するリストの先頭から利用可能なモデルを選びます。",
        "de": "OSIA wählt das erste verfügbare Modell aus der Liste für die Aufgabe.",
        "es": "OSIA elige el primer modelo disponible de la lista de la tarea.",
    },
    "settings.ai_hierarchy_desc": {
        "en": "The chosen model handles the entire turn. When a list has no available model, OSIA uses your manual selection.",
        "fr": "Le modèle choisi traite tout le tour. Si aucun modèle de la liste n’est disponible, OSIA utilise ta sélection manuelle.",
        "zh": "选定的模型负责整个对话轮次。列表中没有可用模型时，OSIA 会使用你手动选择的模型。",
        "ja": "選ばれたモデルがターン全体を担当します。リストに利用可能なモデルがない場合、手動で選んだモデルを使用します。",
        "de": "Das gewählte Modell bearbeitet den gesamten Turn. Ist kein Modell aus der Liste verfügbar, verwendet OSIA deine manuelle Auswahl.",
        "es": "El modelo elegido se encarga de todo el turno. Si la lista no tiene modelos disponibles, OSIA usa tu selección manual.",
    },
    "settings.hierarchy_heavy": {
        "en": "Heavy tasks",
        "fr": "Tâches lourdes",
        "zh": "重型任务",
        "ja": "重いタスク",
        "de": "Schwere Aufgaben",
        "es": "Tareas pesadas",
    },
    "settings.hierarchy_heavy_sub": {
        "en": "Code, refactoring, debugging, architecture, complex reasoning.",
        "fr": "Code, refactorisation, débogage, architecture, raisonnement complexe.",
        "zh": "代码、重构、调试、架构、复杂推理。",
        "ja": "コード、リファクタリング、デバッグ、設計、複雑な推論。",
        "de": "Code, Refactoring, Debugging, Architektur, komplexes Schließen.",
        "es": "Código, refactorización, depuración, arquitectura, razonamiento complejo.",
    },
    "settings.hierarchy_medium": {
        "en": "Medium tasks",
        "fr": "Tâches moyennes",
        "zh": "中型任务",
        "ja": "中程度のタスク",
        "de": "Mittlere Aufgaben",
        "es": "Tareas medianas",
    },
    "settings.hierarchy_medium_sub": {
        "en": "Web, data gathering, email, summaries, routine tasks.",
        "fr": "Web, collecte de données, e-mail, résumés, tâches courantes.",
        "zh": "网页、数据收集、邮件、摘要、日常任务。",
        "ja": "ウェブ、データ収集、メール、要約、日常的なタスク。",
        "de": "Web, Datenerfassung, E-Mail, Zusammenfassungen, Routineaufgaben.",
        "es": "Web, recopilación de datos, correo, resúmenes, tareas rutinarias.",
    },
    "settings.hierarchy_add": {
        "en": "Add model",
        "fr": "Ajouter un modèle",
        "zh": "添加模型",
        "ja": "モデルを追加",
        "de": "Modell hinzufügen",
        "es": "Añadir modelo",
    },
    "settings.hierarchy_empty": {
        "en": "No models — uses the manually selected model.",
        "fr": "Aucun modèle — utilise le modèle sélectionné manuellement.",
        "zh": "无模型 — 使用手动选择的模型。",
        "ja": "モデルなし — 手動で選択したモデルを使用します。",
        "de": "Keine Modelle — verwendet das manuell gewählte Modell.",
        "es": "Sin modelos — usa el modelo seleccionado manualmente.",
    },
    "hierarchy.enabled": {
        "en": "Enable automatic task routing",
        "fr": "Activer le routage automatique des tâches",
        "zh": "启用自动任务路由",
        "ja": "自動タスクルーティングを有効化",
        "de": "Automatisches Aufgaben-Routing aktivieren",
        "es": "Activar el enrutamiento automático de tareas",
    },
    "hierarchy.up": {"en": "Move model up", "fr": "Monter le modèle", "zh": "上移模型", "ja": "モデルを上へ", "de": "Modell nach oben", "es": "Subir modelo"},
    "hierarchy.down": {"en": "Move model down", "fr": "Descendre le modèle", "zh": "下移模型", "ja": "モデルを下へ", "de": "Modell nach unten", "es": "Bajar modelo"},
    "hierarchy.remove": {"en": "Remove model", "fr": "Retirer le modèle", "zh": "移除模型", "ja": "モデルを削除", "de": "Modell entfernen", "es": "Quitar modelo"},
    "hierarchy.save_failed": {
        "en": "OSIA couldn’t save the hierarchy. Try again.",
        "fr": "OSIA n’a pas pu enregistrer la hiérarchie. Réessaie.",
        "zh": "OSIA 无法保存任务层级。请重试。",
        "ja": "タスク階層を保存できませんでした。もう一度お試しください。",
        "de": "OSIA konnte die Hierarchie nicht speichern. Versuche es erneut.",
        "es": "OSIA no pudo guardar la jerarquía. Inténtalo de nuevo.",
    },
    # — Section 4: Live API (voice-to-voice) (Bloc 4) —
    "settings.liveapi": {
        "en": "Live API",
        "fr": "Live API",
        "zh": "实时 API",
        "ja": "Live API",
        "de": "Live-API",
        "es": "Live API",
    },
    "settings.liveapi_sub": {
        "en": "Native voice-to-voice — bypasses Whisper and TTS.",
        "fr": "Voix-à-voix native — contourne Whisper et la synthèse vocale.",
        "zh": "原生语音对语音 — 绕过 Whisper 和语音合成。",
        "ja": "ネイティブな音声対音声 — Whisper と音声合成をバイパスします。",
        "de": "Natives Sprache-zu-Sprache — umgeht Whisper und TTS.",
        "es": "Voz a voz nativa — omite Whisper y la síntesis de voz.",
    },
    "settings.liveapi_desc": {
        "en": "Live API is a real-time, speech-to-speech mode where the model listens and speaks directly, skipping separate transcription and synthesis. It feels more natural but uses more API quota, and your STT and TTS settings are bypassed while it's on.",
        "fr": "Live API est un mode voix-à-voix en temps réel où le modèle écoute et parle directement, sans étape distincte de transcription ni de synthèse. C'est plus naturel mais cela consomme davantage de quota d'API, et vos réglages STT et TTS sont contournés lorsqu'il est actif.",
        "zh": "Live API 是一种实时的语音对语音模式，模型直接聆听和说话，跳过单独的转录与合成步骤。它更自然，但会消耗更多 API 配额，启用时您的 STT 和 TTS 设置将被绕过。",
        "ja": "Live API はリアルタイムの音声対音声モードで、モデルが直接聞いて話し、別個の文字起こしや音声合成を省きます。より自然に感じられますが API の使用量は増え、有効な間は STT と TTS の設定はバイパスされます。",
        "de": "Live-API ist ein Echtzeit-Sprache-zu-Sprache-Modus, in dem das Modell direkt zuhört und spricht und separate Transkription und Synthese überspringt. Das wirkt natürlicher, verbraucht aber mehr API-Kontingent, und Ihre STT- und TTS-Einstellungen werden währenddessen umgangen.",
        "es": "Live API es un modo de voz a voz en tiempo real en el que el modelo escucha y habla directamente, omitiendo la transcripción y la síntesis por separado. Resulta más natural pero consume más cuota de API, y tus ajustes de STT y TTS se omiten mientras está activo.",
    },
    "liveapi.coming_soon": {
        "en": "Coming soon",
        "fr": "Bientôt disponible",
        "zh": "Coming soon",
        "ja": "Coming soon",
        "de": "Coming soon",
        "es": "Coming soon",
    },
    "liveapi.enabled": {
        "en": "Enable Live API voice-to-voice",
        "fr": "Activer la Live API voix-à-voix",
        "zh": "启用实时 API 语音对语音",
        "ja": "Live API 音声対音声を有効化",
        "de": "Live-API Sprache-zu-Sprache aktivieren",
        "es": "Activar Live API de voz a voz",
    },
    "liveapi.notice": {
        "en": "Live API mode: STT (Whisper) and Voice Providers (TTS) are "
              "automatically disabled when Live API is active.",
        "fr": "Mode Live API : la transcription (Whisper) et les fournisseurs "
              "vocaux (synthèse) sont automatiquement désactivés lorsque la "
              "Live API est active.",
        "zh": "实时 API 模式：当实时 API 处于活动状态时，语音转文字（Whisper）和"
              "语音提供商（TTS）会自动禁用。",
        "ja": "Live API モード：Live API が有効な場合、音声認識（Whisper）と音声"
              "プロバイダー（TTS）は自動的に無効になります。",
        "de": "Live-API-Modus: Spracherkennung (Whisper) und Sprachanbieter "
              "(TTS) werden automatisch deaktiviert, wenn die Live-API aktiv ist.",
        "es": "Modo Live API: la transcripción (Whisper) y los proveedores de "
              "voz (TTS) se desactivan automáticamente cuando la Live API está "
              "activa.",
    },
    # — Optional wake-word activation —
    "settings.wake_word_enabled": {
        "en": "Activate by saying “Hé OSIA” (O-ssia)",
        "fr": "Déclencher en disant « Hé OSIA » (O-ssia)",
        "zh": "说“Hé OSIA”（O-ssia）唤醒",
        "ja": "「Hé OSIA」（O-ssia）と呼んで起動",
        "de": "Mit „Hé OSIA“ (O-ssia) aktivieren",
        "es": "Activar diciendo «Hé OSIA» (O-ssia)",
    },
    "settings.wake_development": {
        "en": "Local voice activation · Preview",
        "fr": "Activation vocale locale · Aperçu",
        "zh": "本地语音唤醒 · 预览",
        "ja": "ローカル音声起動 · プレビュー",
        "de": "Lokale Sprachaktivierung · Vorschau",
        "es": "Activación de voz local · Vista previa",
    },
    "settings.wake_description": {
        "en": "Optional offline listening for “Hé OSIA”. Microphone audio stays in memory and is not saved. Ctrl+Alt+P always starts manual listening. Preview: detection may vary with your voice and microphone.",
        "fr": "Écoute facultative et hors ligne de « Hé OSIA ». Le son du micro reste en mémoire, sans sauvegarde. Ctrl+Alt+P lance toujours l’écoute manuelle. Aperçu : la détection peut varier selon votre voix et votre micro.",
        "zh": "可选的离线“Hé OSIA”唤醒。麦克风音频仅保留在内存中，不保存。Ctrl+Alt+P 始终可手动聆听。预览：效果因声音和麦克风而异。",
        "ja": "任意のオフライン「Hé OSIA」検出。音声はメモリ内のみで保存されません。Ctrl+Alt+P で手動起動できます。プレビュー：声やマイクにより精度が変わります。",
        "de": "Optionales Offline-Erkennen von „Hé OSIA“. Mikrofon-Audio bleibt im Speicher und wird nicht gespeichert. Ctrl+Alt+P startet weiterhin manuell. Vorschau: Erkennung variiert je nach Stimme und Mikrofon.",
        "es": "Escucha opcional y sin conexión de «Hé OSIA». El audio permanece en memoria y no se guarda. Ctrl+Alt+P siempre inicia la escucha manual. Vista previa: la detección varía según la voz y el micrófono.",
    },
    # — Scheduled Tasks / Cron (Bloc 5) —
    "settings.cron": {
        "en": "Scheduled Tasks",
        "fr": "Tâches planifiées",
        "zh": "定时任务",
        "ja": "スケジュールされたタスク",
        "de": "Geplante Aufgaben",
        "es": "Tareas programadas",
    },
    "settings.cron_sub": {
        "en": "Run a task automatically on a schedule. OSIA executes the "
              "description like a spoken command.",
        "fr": "Exécuter une tâche automatiquement selon un horaire. OSIA "
              "exécute la description comme une commande vocale.",
        "zh": "按计划自动运行任务。OSIA 会像执行语音命令一样执行该描述。",
        "ja": "スケジュールに沿ってタスクを自動実行します。OSIA は説明を音声コマンド"
              "のように実行します。",
        "de": "Eine Aufgabe automatisch nach einem Zeitplan ausführen. OSIA "
              "führt die Beschreibung wie einen Sprachbefehl aus.",
        "es": "Ejecuta una tarea automáticamente según un horario. OSIA ejecuta "
              "la descripción como un comando de voz.",
    },
    "settings.cron_desc": {
        "en": "Schedule OSIA to run a task on its own — write it in plain language and OSIA executes it like a spoken command. Choose a repeating interval or a one-time date, and link each task to a conversation if you like.",
        "fr": "Planifiez OSIA pour qu'il exécute une tâche de lui-même — rédigez-la en langage courant et OSIA l'exécute comme une commande vocale. Choisissez un intervalle récurrent ou une date unique, et reliez chaque tâche à une conversation si vous le souhaitez.",
        "zh": "安排 OSIA 自动执行任务 — 用日常语言编写任务，OSIA 会像执行语音命令一样执行它。选择重复间隔或一次性日期，也可选择将每个任务关联到某个对话。",
        "ja": "OSIA がタスクを自動で実行するようにスケジュールします — 普段の言葉で書けば、OSIA はそれを音声コマンドのように実行します。繰り返し間隔か一度きりの日時を選び、必要に応じて各タスクを会話に紐づけられます。",
        "de": "Planen Sie, dass OSIA eine Aufgabe selbstständig ausführt — formulieren Sie sie in normaler Sprache, und OSIA führt sie wie einen Sprachbefehl aus. Wählen Sie ein wiederkehrendes Intervall oder ein einmaliges Datum und verknüpfen Sie jede Aufgabe bei Bedarf mit einer Unterhaltung.",
        "es": "Programa a OSIA para que ejecute una tarea por sí solo — escríbela en lenguaje natural y OSIA la ejecuta como un comando de voz. Elige un intervalo repetido o una fecha única, y vincula cada tarea a una conversación si lo deseas.",
    },
    "cron.add": {
        "en": "Add task",
        "fr": "Ajouter une tâche",
        "zh": "添加任务",
        "ja": "タスクを追加",
        "de": "Aufgabe hinzufügen",
        "es": "Añadir tarea",
    },
    "cron.task_placeholder": {
        "en": "What should OSIA do?",
        "fr": "Que doit faire OSIA ?",
        "zh": "OSIA 应该做什么？",
        "ja": "OSIA に何をさせますか？",
        "de": "Was soll OSIA tun?",
        "es": "¿Qué debe hacer OSIA?",
    },
    "cron.empty": {
        "en": "No scheduled tasks.",
        "fr": "Aucune tâche planifiée.",
        "zh": "暂无定时任务。",
        "ja": "スケジュールされたタスクはありません。",
        "de": "Keine geplanten Aufgaben.",
        "es": "No hay tareas programadas.",
    },
    "cron.model_default": {
        "en": "Default/current model",
        "fr": "ModÃ¨le par dÃ©faut/actuel",
        "zh": "é»˜è®¤/å½“å‰æ¨¡åž‹",
        "ja": "ãƒ‡ãƒ•ã‚©ãƒ«ãƒˆ/ç¾åœ¨ã®ãƒ¢ãƒ‡ãƒ«",
        "de": "Standard-/aktuelles Modell",
        "es": "Modelo predeterminado/actual",
    },
    "cron.conflict": {
        "en": "Scheduled tasks changed elsewhere. The list was refreshed. Please reapply your edit.",
        "fr": "Les tâches planifiées ont changé ailleurs. La liste a été actualisée. Réappliquez votre modification.",
    },
    "cron.run_window": {
        "en": "Limit start hours", "fr": "Limiter les heures de départ",
        "zh": "限制启动时段", "ja": "開始時間帯を制限",
        "de": "Startzeit begrenzen", "es": "Limitar el horario de inicio",
    },
    "cron.run_window_start": {
        "en": "From", "fr": "De", "zh": "开始", "ja": "開始",
        "de": "Von", "es": "Desde",
    },
    "cron.run_window_end": {
        "en": "Until", "fr": "Jusqu’à", "zh": "结束", "ja": "終了",
        "de": "Bis", "es": "Hasta",
    },
    "cron.run_window_help": {
        "en": "Uses the PC’s local time. If an occurrence is due outside these hours, it waits until the window opens.",
        "fr": "Heure locale du PC. Une tâche due en dehors de la plage attend sa prochaine ouverture.",
        "zh": "使用电脑本地时间。到期时若不在时段内，任务会等待下次开放。",
        "ja": "PC の現地時刻を使用します。時間帯外に期限が来たタスクは次の開始時刻まで待機します。",
        "de": "Es gilt die Ortszeit des PCs. Aufgaben außerhalb des Zeitfensters warten bis zum nächsten Beginn.",
        "es": "Usa la hora local del PC. Las tareas previstas fuera del horario esperan hasta la siguiente apertura.",
    },
    "cron.run_window_invalid": {
        "en": "Choose different start and end times.", "fr": "Choisissez des heures de début et de fin différentes.",
        "zh": "请选择不同的开始和结束时间。", "ja": "開始と終了には異なる時刻を選択してください。",
        "de": "Wählen Sie unterschiedliche Start- und Endzeiten.", "es": "Elige horas de inicio y fin diferentes.",
    },
    "cron.model_invalid": {
        "en": "Choose a valid model.",
        "fr": "Choisissez un modÃ¨le valide.",
        "zh": "è¯·é€‰æ‹©æœ‰æ•ˆæ¨¡åž‹ã€‚",
        "ja": "æœ‰åŠ¹ãªãƒ¢ãƒ‡ãƒ«ã‚’é¸ã‚“ã§ãã ã•ã„ã€‚",
        "de": "WÃ¤hlen Sie ein gÃ¼ltiges Modell.",
        "es": "Elige un modelo vÃ¡lido.",
    },
    "cron.disable": {
        "en": "Disable task", "fr": "Désactiver la tâche", "zh": "停用任务",
        "ja": "タスクを無効化", "de": "Aufgabe deaktivieren",
        "es": "Desactivar tarea",
    },
    "cron.every_minutes": {
        "en": "Every … minutes",
        "fr": "Toutes les … minutes",
        "zh": "每 … 分钟",
        "ja": "… 分ごと",
        "de": "Alle … Minuten",
        "es": "Cada … minutos",
    },
    "cron.every_hours": {
        "en": "Every … hours",
        "fr": "Toutes les … heures",
        "zh": "每 … 小时",
        "ja": "… 時間ごと",
        "de": "Alle … Stunden",
        "es": "Cada … horas",
    },
    "cron.every_days": {
        "en": "Every … days",
        "fr": "Tous les … jours",
        "zh": "每 … 天",
        "ja": "… 日ごと",
        "de": "Alle … Tage",
        "es": "Cada … días",
    },
    "cron.daily_at": {
        "en": "Daily at …",
        "fr": "Chaque jour à …",
        "zh": "每天 …",
        "ja": "毎日 …",
        "de": "Täglich um …",
        "es": "Cada día a las …",
    },
    # Schedule-type selector per task: a repeating schedule vs a single run.
    "cron.type_repeat": {
        "en": "Repeat",
        "fr": "Répéter",
        "zh": "重复",
        "ja": "繰り返し",
        "de": "Wiederholen",
        "es": "Repetir",
    },
    "cron.type_once": {
        "en": "Once",
        "fr": "Une fois",
        "zh": "一次",
        "ja": "一回",
        "de": "Einmalig",
        "es": "Una vez",
    },
    # Date-field placeholder (mask hint only — the parser always reads
    # day/month/year by position regardless of the localized letters).
    "cron.once_date_placeholder": {
        "en": "DD/MM/YYYY",
        "fr": "JJ/MM/AAAA",
        "zh": "日/月/年",
        "ja": "日/月/年",
        "de": "TT/MM/JJJJ",
        "es": "DD/MM/AAAA",
    },
    # Conversation association for scheduled tasks
    "cron.conversation": {
        "en": "Conversation",
        "fr": "Conversation",
        "zh": "对话",
        "ja": "会話",
        "de": "Unterhaltung",
        "es": "Conversación",
    },
    "cron.conversation_none": {
        "en": "None",
        "fr": "Aucune",
        "zh": "无",
        "ja": "なし",
        "de": "Keine",
        "es": "Ninguna",
    },
    "cron.conversation_dialog_title": {
        "en": "Link a conversation",
        "fr": "Associer une conversation",
        "zh": "关联对话",
        "ja": "会話をリンク",
        "de": "Unterhaltung verknüpfen",
        "es": "Vincular una conversación",
    },
    "cron.conversation_dialog_sub": {
        "en": "Pick a conversation to keep context across runs, or none to "
              "start fresh each time.",
        "fr": "Choisissez une conversation pour conserver le contexte entre les "
              "exécutions, ou aucune pour repartir de zéro à chaque fois.",
        "zh": "选择一个对话以在多次运行间保留上下文，或选择「无」以每次重新开始。",
        "ja": "実行間でコンテキストを保持する会話を選択するか、「なし」で毎回最初から"
              "開始します。",
        "de": "Wählen Sie eine Unterhaltung, um den Kontext über Läufe hinweg zu "
              "behalten, oder keine, um jedes Mal neu zu beginnen.",
        "es": "Elige una conversación para mantener el contexto entre ejecuciones, "
              "o ninguna para empezar de cero cada vez.",
    },
    "cron.conversation_none_option": {
        "en": "None (new conversation each time)",
        "fr": "Aucune (nouvelle conversation à chaque fois)",
        "zh": "无（每次新建对话）",
        "ja": "なし（毎回新しい会話）",
        "de": "Keine (jedes Mal neue Unterhaltung)",
        "es": "Ninguna (conversación nueva cada vez)",
    },
    "cron.conversation_empty": {
        "en": "No conversations yet.",
        "fr": "Aucune conversation pour l'instant.",
        "zh": "暂无对话。",
        "ja": "まだ会話がありません。",
        "de": "Noch keine Unterhaltungen.",
        "es": "Aún no hay conversaciones.",
    },
    # — Heartbeat / system monitoring (Bloc 5) —
    "settings.heartbeat": {
        "en": "Heartbeat",
        "fr": "Surveillance système",
        "zh": "系统监控",
        "ja": "システム監視",
        "de": "Systemüberwachung",
        "es": "Monitor del sistema",
    },
    "settings.heartbeat_sub": {
        "en": "Monitor system health and speak an alert when a metric crosses "
              "its threshold.",
        "fr": "Surveille l'état du système et émet une alerte vocale lorsqu'une "
              "métrique dépasse son seuil.",
        "zh": "监控系统状态，当某项指标超过阈值时发出语音警报。",
        "ja": "システムの状態を監視し、指標がしきい値を超えたら音声で警告します。",
        "de": "Überwacht den Systemzustand und gibt eine Sprachwarnung aus, wenn "
              "ein Messwert seinen Schwellenwert überschreitet.",
        "es": "Supervisa el estado del sistema y emite una alerta de voz cuando "
              "una métrica supera su umbral.",
    },
    "settings.heartbeat_desc": {
        "en": "Heartbeat watches your computer's CPU, RAM, disk, and network, and speaks an alert when a metric crosses the threshold you set. Turn it on and pick the metrics to monitor, or leave it off if you don't need background checks.",
        "fr": "La surveillance système suit le processeur, la mémoire, le disque et le réseau de votre ordinateur, et émet une alerte vocale lorsqu'une métrique dépasse le seuil que vous avez fixé. Activez-la et choisissez les métriques à surveiller, ou laissez-la désactivée si vous n'avez pas besoin de vérifications en arrière-plan.",
        "zh": "系统监控会跟踪电脑的 CPU、内存、磁盘和网络，当某项指标超过您设定的阈值时发出语音警报。开启它并选择要监控的指标，如果不需要后台检查，则可保持关闭。",
        "ja": "システム監視はコンピューターの CPU・メモリ・ディスク・ネットワークを監視し、指標が設定したしきい値を超えると音声で警告します。オンにして監視する指標を選んでください。バックグラウンドのチェックが不要ならオフのままにします。",
        "de": "Die Systemüberwachung beobachtet CPU, Arbeitsspeicher, Festplatte und Netzwerk Ihres Computers und gibt eine Sprachwarnung aus, wenn ein Messwert den von Ihnen festgelegten Schwellenwert überschreitet. Schalten Sie sie ein und wählen Sie die zu überwachenden Messwerte, oder lassen Sie sie aus, wenn Sie keine Hintergrundprüfungen benötigen.",
        "es": "El monitor del sistema vigila la CPU, la memoria, el disco y la red de tu computadora, y emite una alerta de voz cuando una métrica supera el umbral que fijaste. Actívalo y elige las métricas a vigilar, o déjalo desactivado si no necesitas comprobaciones en segundo plano.",
    },
    "heartbeat.enabled": {
        "en": "Enable system monitoring",
        "fr": "Activer la surveillance système",
        "zh": "启用系统监控",
        "ja": "システム監視を有効化",
        "de": "Systemüberwachung aktivieren",
        "es": "Activar la monitorización del sistema",
    },
    "heartbeat.interval": {
        "en": "Check interval (minutes)",
        "fr": "Intervalle de vérification (minutes)",
        "zh": "检查间隔（分钟）",
        "ja": "チェック間隔（分）",
        "de": "Prüfintervall (Minuten)",
        "es": "Intervalo de comprobación (minutos)",
    },
    "heartbeat.check_cpu": {
        "en": "CPU usage",
        "fr": "Utilisation CPU",
        "zh": "CPU 使用率",
        "ja": "CPU 使用率",
        "de": "CPU-Auslastung",
        "es": "Uso de CPU",
    },
    "heartbeat.check_ram": {
        "en": "RAM usage",
        "fr": "Utilisation RAM",
        "zh": "内存使用率",
        "ja": "RAM 使用率",
        "de": "RAM-Auslastung",
        "es": "Uso de RAM",
    },
    "heartbeat.check_disk": {
        "en": "Disk space",
        "fr": "Espace disque",
        "zh": "磁盘空间",
        "ja": "ディスク容量",
        "de": "Speicherplatz",
        "es": "Espacio en disco",
    },
    "heartbeat.check_network": {
        "en": "Internet connectivity",
        "fr": "Connectivité Internet",
        "zh": "网络连接",
        "ja": "インターネット接続",
        "de": "Internetverbindung",
        "es": "Conectividad a Internet",
    },
    "heartbeat.hint_usage": {
        "en": "Alert when usage exceeds this %.",
        "fr": "Alerte lorsque l'utilisation dépasse ce %.",
        "zh": "使用率超过此百分比时发出警报。",
        "ja": "使用率がこの％を超えたら警告します。",
        "de": "Warnen, wenn die Auslastung diesen % übersteigt.",
        "es": "Alertar cuando el uso supere este %.",
    },
    "heartbeat.hint_disk": {
        "en": "Alert when free space falls below this %.",
        "fr": "Alerte lorsque l'espace libre passe sous ce %.",
        "zh": "可用空间低于此百分比时发出警报。",
        "ja": "空き容量がこの％を下回ったら警告します。",
        "de": "Warnen, wenn der freie Speicher unter diesen % fällt.",
        "es": "Alertar cuando el espacio libre baje de este %.",
    },
    "heartbeat.hint_network": {
        "en": "Alert when the connectivity check fails.",
        "fr": "Alerte lorsque le test de connexion échoue.",
        "zh": "连接检测失败时发出警报。",
        "ja": "接続チェックに失敗したら警告します。",
        "de": "Warnen, wenn die Verbindungsprüfung fehlschlägt.",
        "es": "Alertar cuando falle la comprobación de conexión.",
    },
    # Spoken alert messages (TTS) — {value} is the measured percentage.
    "heartbeat.alert_cpu": {
        "en": "Alert: CPU usage is high, at {value} percent.",
        "fr": "Alerte : l'utilisation du processeur est élevée, à {value} pour cent.",
        "zh": "警报：CPU 使用率过高，已达 {value}%。",
        "ja": "警告：CPU 使用率が高く、{value}％です。",
        "de": "Warnung: Die CPU-Auslastung ist hoch, bei {value} Prozent.",
        "es": "Alerta: el uso de CPU es alto, al {value} por ciento.",
    },
    "heartbeat.alert_ram": {
        "en": "Alert: memory usage is high, at {value} percent.",
        "fr": "Alerte : l'utilisation de la mémoire est élevée, à {value} pour cent.",
        "zh": "警报：内存使用率过高，已达 {value}%。",
        "ja": "警告：メモリ使用率が高く、{value}％です。",
        "de": "Warnung: Die Speicherauslastung ist hoch, bei {value} Prozent.",
        "es": "Alerta: el uso de memoria es alto, al {value} por ciento.",
    },
    "heartbeat.alert_disk": {
        "en": "Alert: disk space is low, {value} percent free.",
        "fr": "Alerte : l'espace disque est faible, {value} pour cent disponible.",
        "zh": "警报：磁盘空间不足，仅剩 {value}% 可用。",
        "ja": "警告：ディスク容量が少なく、空きは {value}％です。",
        "de": "Warnung: Wenig Speicherplatz, {value} Prozent frei.",
        "es": "Alerta: queda poco espacio en disco, {value} por ciento libre.",
    },
    "heartbeat.alert_network": {
        "en": "Alert: internet connectivity appears to be down.",
        "fr": "Alerte : la connexion Internet semble interrompue.",
        "zh": "警报：互联网连接似乎已中断。",
        "ja": "警告：インターネット接続が切断されているようです。",
        "de": "Warnung: Die Internetverbindung scheint unterbrochen zu sein.",
        "es": "Alerta: la conexión a Internet parece estar caída.",
    },
    # — API endpoint fallback (Bloc 5) —
    "settings.api_fallback": {
        "en": "API Fallback",
        "fr": "Secours API",
        "zh": "API 备用端点",
        "ja": "API フォールバック",
        "de": "API-Fallback",
        "es": "Respaldo de API",
    },
    "settings.api_fallback_sub": {
        "en": "Alternate API endpoints. If a provider's primary endpoint fails "
              "to connect, OSIA retries the request on its fallback URL.",
        "fr": "Points d'accès API alternatifs. Si le point d'accès principal "
              "d'un fournisseur ne répond pas, OSIA réessaie la requête sur "
              "l'URL de secours.",
        "zh": "备用 API 端点。如果某个提供商的主端点无法连接，OSIA 会在其备用 URL "
              "上重试请求。",
        "ja": "代替 API エンドポイント。プロバイダーの主エンドポイントに接続できない"
              "場合、OSIA はフォールバック URL でリクエストを再試行します。",
        "de": "Alternative API-Endpunkte. Wenn der primäre Endpunkt eines "
              "Anbieters keine Verbindung herstellt, wiederholt OSIA die "
              "Anfrage über die Fallback-URL.",
        "es": "Endpoints de API alternativos. Si el endpoint principal de un "
              "proveedor no conecta, OSIA reintenta la solicitud en su URL de "
              "respaldo.",
    },
    "api_fallback.primary": {
        "en": "Primary URL",
        "fr": "URL principale",
        "zh": "主 URL",
        "ja": "プライマリ URL",
        "de": "Primäre URL",
        "es": "URL principal",
    },
    "api_fallback.fallback": {
        "en": "Fallback URL",
        "fr": "URL de secours",
        "zh": "备用 URL",
        "ja": "フォールバック URL",
        "de": "Fallback-URL",
        "es": "URL de respaldo",
    },
    "api_fallback.fallback_placeholder": {
        "en": "Optional fallback base URL",
        "fr": "URL de base de secours (optionnel)",
        "zh": "可选的备用基础 URL",
        "ja": "任意のフォールバック ベース URL",
        "de": "Optionale Fallback-Basis-URL",
        "es": "URL base de respaldo (opcional)",
    },
    # — API key fallback hierarchy —
    "settings.api_keys": {
        "en": "API Key Fallback",
        "fr": "Clés API de secours",
        "zh": "API 密钥备用",
        "ja": "API キーのフォールバック",
        "de": "API-Schlüssel-Fallback",
        "es": "Respaldo de claves API",
    },
    "settings.api_keys_sub": {
        "en": "Add backup API keys per provider. If a key hits a rate limit or "
              "auth error, OSIA tries the next key before switching models.",
        "fr": "Ajoutez des clés API de secours par fournisseur. Si une clé "
              "atteint une limite de débit ou une erreur d'authentification, "
              "OSIA essaie la clé suivante avant de changer de modèle.",
        "zh": "为每个提供商添加备用 API 密钥。当某个密钥触发速率限制或认证错误时，"
              "OSIA 会先尝试下一个密钥，然后才切换模型。",
        "ja": "プロバイダーごとに予備の API キーを追加します。キーがレート制限や認証"
              "エラーに達すると、OSIA はモデルを切り替える前に次のキーを試します。",
        "de": "Fügen Sie pro Anbieter Ersatz-API-Schlüssel hinzu. Erreicht ein "
              "Schlüssel ein Ratenlimit oder einen Authentifizierungsfehler, "
              "versucht OSIA den nächsten Schlüssel, bevor das Modell gewechselt "
              "wird.",
        "es": "Añade claves API de respaldo por proveedor. Si una clave alcanza "
              "un límite de tasa o un error de autenticación, OSIA prueba la "
              "siguiente clave antes de cambiar de modelo.",
    },
    "settings.api_keys_desc": {
        "en": "Add several API keys for the same provider so OSIA keeps working when one is rate-limited or rejected. It rotates to the next key automatically before switching models — useful if you juggle multiple or free-tier keys.",
        "fr": "Ajoutez plusieurs clés API pour un même fournisseur afin qu'OSIA continue de fonctionner lorsqu'une clé est limitée ou refusée. Il passe automatiquement à la clé suivante avant de changer de modèle — pratique si vous jonglez avec plusieurs clés ou des clés gratuites.",
        "zh": "为同一提供商添加多个 API 密钥，这样当某个密钥被限流或拒绝时 OSIA 仍能继续工作。它会在切换模型之前自动轮换到下一个密钥 — 当您使用多个密钥或免费额度密钥时很有用。",
        "ja": "同じプロバイダーに複数の API キーを追加しておくと、あるキーがレート制限や拒否に遭っても OSIA は動作を続けられます。モデルを切り替える前に自動的に次のキーへ切り替わるため、複数のキーや無料枠のキーを使い分ける場合に便利です。",
        "de": "Fügen Sie mehrere API-Schlüssel für denselben Anbieter hinzu, damit OSIA weiterarbeitet, wenn einer ein Ratenlimit oder einen Authentifizierungsfehler erreicht. Es wechselt automatisch zum nächsten Schlüssel, bevor das Modell gewechselt wird — praktisch, wenn Sie mehrere oder kostenlose Schlüssel nutzen.",
        "es": "Añade varias claves API para el mismo proveedor para que OSIA siga funcionando cuando una alcanza su límite o es rechazada. Rota automáticamente a la siguiente clave antes de cambiar de modelo, útil si manejas varias claves o claves gratuitas.",
    },
    "api_keys.select_provider": {
        "en": "Select a provider to manage its keys…",
        "fr": "Choisissez un fournisseur pour gérer ses clés…",
        "zh": "选择一个提供商以管理其密钥…",
        "ja": "キーを管理するプロバイダーを選択…",
        "de": "Anbieter auswählen, um seine Schlüssel zu verwalten…",
        "es": "Elige un proveedor para gestionar sus claves…",
    },
    "api_keys.no_providers": {
        "en": "No providers configured yet — add an API key above first.",
        "fr": "Aucun fournisseur configuré — ajoutez d'abord une clé API ci-dessus.",
        "zh": "尚未配置任何提供商——请先在上方添加 API 密钥。",
        "ja": "設定済みのプロバイダーがありません。まず上で API キーを追加してください。",
        "de": "Noch keine Anbieter konfiguriert — fügen Sie zuerst oben einen "
              "API-Schlüssel hinzu.",
        "es": "Aún no hay proveedores configurados: añade primero una clave API "
              "arriba.",
    },
    "api_keys.dialog_title": {
        "en": "{name} API keys",
        "fr": "Clés API {name}",
        "zh": "{name} API 密钥",
        "ja": "{name} API キー",
        "de": "{name} API-Schlüssel",
        "es": "Claves API de {name}",
    },
    "api_keys.dialog_sub": {
        "en": "The first key is primary. The others are tried in order when it "
              "fails with a rate limit or auth error.",
        "fr": "La première clé est principale. Les autres sont essayées dans "
              "l'ordre en cas de limite de débit ou d'erreur d'authentification.",
        "zh": "第一个密钥为主密钥。当其触发速率限制或认证错误时，将按顺序尝试其余密钥。",
        "ja": "最初のキーが主キーです。レート制限や認証エラーで失敗すると、残りのキーが"
              "順番に試されます。",
        "de": "Der erste Schlüssel ist primär. Die übrigen werden der Reihe nach "
              "versucht, wenn er mit einem Ratenlimit oder Authentifizierungs"
              "fehler fehlschlägt.",
        "es": "La primera clave es la principal. Las demás se prueban en orden "
              "cuando falla por límite de tasa o error de autenticación.",
    },
    "api_keys.primary": {
        "en": "Primary",
        "fr": "Principale",
        "zh": "主密钥",
        "ja": "主キー",
        "de": "Primär",
        "es": "Principal",
    },
    "api_keys.fallback_n": {
        "en": "Fallback {n}",
        "fr": "Secours {n}",
        "zh": "备用 {n}",
        "ja": "予備 {n}",
        "de": "Fallback {n}",
        "es": "Respaldo {n}",
    },
    "api_keys.key_placeholder": {
        "en": "API key",
        "fr": "Clé API",
        "zh": "API 密钥",
        "ja": "API キー",
        "de": "API-Schlüssel",
        "es": "Clave API",
    },
    "api_keys.add": {
        "en": "Add key",
        "fr": "Ajouter une clé",
        "zh": "添加密钥",
        "ja": "キーを追加",
        "de": "Schlüssel hinzufügen",
        "es": "Añadir clave",
    },
    # — OSIA tab (Bloc 6): personality + skills —
    "osia.personality": {
        "en": "Personality",
        "fr": "Personnalité",
        "zh": "个性",
        "ja": "性格",
        "de": "Persönlichkeit",
        "es": "Personalidad",
    },
    "osia.personality_sub": {
        "en": "Define OSIA's tone and allowed preferences. Applied on every "
              "turn without changing tools or capabilities.",
        "fr": "Définissez le ton et les préférences autorisées d'OSIA. Appliqué "
              "à chaque tour sans modifier les outils ni les capacités.",
        "zh": "定义 OSIA 的语气和允许的偏好。每轮都会应用，但不会更改工具或功能。",
        "ja": "OSIA の話し方と許可された設定を定義します。各ターンに適用されますが、"
              "ツールや機能は変更しません。",
        "de": "Definieren Sie OSIAs Ton und zulässige Präferenzen. Wird in "
              "jedem Zug angewendet, ohne Tools oder Fähigkeiten zu ändern.",
        "es": "Define el tono y las preferencias permitidas de OSIA. Se aplica "
              "en cada turno sin cambiar herramientas ni capacidades.",
    },
    "osia.reset_default": {
        "en": "Reset to default",
        "fr": "Réinitialiser",
        "zh": "恢复默认",
        "ja": "デフォルトに戻す",
        "de": "Zurücksetzen",
        "es": "Restablecer",
    },
    "osia.skills": {
        "en": "Skills",
        "fr": "Compétences",
        "zh": "技能",
        "ja": "スキル",
        "de": "Fähigkeiten",
        "es": "Habilidades",
    },
    "osia.skills_sub": {
        "en": "Reusable instructions only. They add no tools or "
              "capabilities.",
        "fr": "Instructions réutilisables uniquement. Elles n'ajoutent aucun "
              "outil ni capacité.",
        "zh": "仅作为可复用指令；不会添加工具或功能。",
        "ja": "再利用可能な指示のみです。ツールや機能は追加しません。",
        "de": "Nur wiederverwendbare Anweisungen. Sie fügen keine Tools "
              "oder Fähigkeiten hinzu.",
        "es": "Solo instrucciones reutilizables. No añaden herramientas ni "
              "capacidades.",
    },
    "osia.skills_empty": {
        "en": "No skills yet. Create one with +.",
        "fr": "Aucune compétence. Créez-en une avec +.",
        "zh": "暂无技能。点击 + 创建一个。",
        "ja": "スキルがありません。+ で作成してください。",
        "de": "Noch keine Fähigkeiten. Erstellen Sie eine mit +.",
        "es": "Aún no hay habilidades. Crea una con +.",
    },
    "osia.skill_add": {
        "en": "New skill",
        "fr": "Nouvelle compétence",
        "zh": "新技能",
        "ja": "新しいスキル",
        "de": "Neue Fähigkeit",
        "es": "Nueva habilidad",
    },
    "osia.skill_edit": {
        "en": "Edit",
        "fr": "Modifier",
        "zh": "编辑",
        "ja": "編集",
        "de": "Bearbeiten",
        "es": "Editar",
    },
    "osia.skill_delete": {
        "en": "Delete",
        "fr": "Supprimer",
        "zh": "删除",
        "ja": "削除",
        "de": "Löschen",
        "es": "Eliminar",
    },
    "osia.skill_toggle": {
        "en": "Enable or disable this skill",
        "fr": "Activer ou désactiver cette compétence",
        "zh": "启用或禁用此技能",
        "ja": "このスキルを有効/無効にする",
        "de": "Diese Fähigkeit aktivieren oder deaktivieren",
        "es": "Activar o desactivar esta habilidad",
    },
    "osia.skill_close": {
        "en": "Close",
        "fr": "Fermer",
        "zh": "关闭",
        "ja": "閉じる",
        "de": "Schließen",
        "es": "Cerrar",
    },
    "osia.skill_new_title": {
        "en": "New skill",
        "fr": "Nouvelle compétence",
        "zh": "新技能",
        "ja": "新しいスキル",
        "de": "Neue Fähigkeit",
        "es": "Nueva habilidad",
    },
    "osia.skill_new_prompt": {
        "en": "Skill name:",
        "fr": "Nom de la compétence :",
        "zh": "技能名称：",
        "ja": "スキル名：",
        "de": "Name der Fähigkeit:",
        "es": "Nombre de la habilidad:",
    },
    # — Chat page (input row + empty state) —
    "chat.attach_file": {
        "en": "Attach a file",
        "fr": "Joindre un fichier",
        "zh": "附加文件",
        "ja": "ファイルを添付",
        "de": "Datei anhängen",
        "es": "Adjuntar un archivo",
    },
    "chat.attachment_file": {"en": "File", "fr": "Fichier"},
    "chat.attachment_image": {"en": "Image", "fr": "Image"},
    "chat.attachment_remove": {
        "en": "Remove {name}",
        "fr": "Retirer {name}",
    },
    "chat.attachment_error_missing": {
        "en": "{name} no longer exists. Remove it or select it again.",
        "fr": "{name} n’existe plus. Retirez-le ou sélectionnez-le à nouveau.",
    },
    "chat.attachment_error_regular": {
        "en": "{name} is not a regular file and cannot be attached.",
        "fr": "{name} n’est pas un fichier ordinaire et ne peut pas être joint.",
    },
    "chat.attachment_error_empty": {
        "en": "{name} is empty and cannot be attached.",
        "fr": "{name} est vide et ne peut pas être joint.",
    },
    "chat.attachment_error_unreadable": {
        "en": "{name} cannot be read. Check access or remove it.",
        "fr": "{name} ne peut pas être lu. Vérifiez l’accès ou retirez-le.",
    },
    "chat.attachment_error_changed": {
        "en": "{name} changed after selection. Remove it and attach it again.",
        "fr": "{name} a changé après sa sélection. Retirez-le puis joignez-le à nouveau.",
    },
    "chat.attachment_error_provider": {
        "en": "The selected provider cannot accept {name}. Keep the draft and choose another provider or remove the file.",
        "fr": "Le fournisseur sélectionné ne peut pas accepter {name}. Conservez le brouillon et choisissez un autre fournisseur ou retirez le fichier.",
    },
    "chat.attachment_error_model": {
        "en": "The selected model cannot analyze {name}. Keep the draft and choose a compatible model or remove the file.",
        "fr": "Le modèle sélectionné ne peut pas analyser {name}. Conservez le brouillon et choisissez un modèle compatible ou retirez le fichier.",
    },
    "chat.attachment_error_mime": {
        "en": "The selected provider/model does not accept the format of {name}.",
        "fr": "Le fournisseur ou modèle sélectionné n’accepte pas le format de {name}.",
    },
    "chat.attachment_error_size": {
        "en": "{name} exceeds the selected provider’s image limit. The draft was kept.",
        "fr": "{name} dépasse la limite d’image du fournisseur sélectionné. Le brouillon a été conservé.",
    },
    "chat.attachment_error_count": {
        "en": "The selected provider accepts fewer images in one request. Remove one or more images.",
        "fr": "Le fournisseur sélectionné accepte moins d’images par requête. Retirez une ou plusieurs images.",
    },
    "chat.attachment_error_resources": {
        "en": "The image cannot be prepared safely with the currently available memory.",
        "fr": "L’image ne peut pas être préparée en sécurité avec la mémoire actuellement disponible.",
    },
    "chat.attachment_error_invalid": {
        "en": "The attachment draft is invalid. Remove the affected file and try again.",
        "fr": "Le brouillon de pièces jointes est invalide. Retirez le fichier concerné puis réessayez.",
    },
    "chat.input_placeholder": {
        "en": "Message…",
        "fr": "Message…",
        "zh": "消息…",
        "ja": "メッセージ…",
        "de": "Nachricht…",
        "es": "Mensaje…",
    },
    "chat.send": {
        "en": "Send",
        "fr": "Envoyer",
        "zh": "发送",
        "ja": "送信",
        "de": "Senden",
        "es": "Enviar",
    },
    "chat.thinking.title": {
        "en": "Thinking", "fr": "Réflexion", "zh": "思考",
        "ja": "思考", "de": "Denken", "es": "Razonamiento",
    },
    "chat.thinking.expand": {
        "en": "Expand activity", "fr": "Développer l’activité",
        "zh": "展开活动", "ja": "アクティビティを展開",
        "de": "Aktivität erweitern", "es": "Ampliar actividad",
    },
    "chat.thinking.collapse": {
        "en": "Collapse activity", "fr": "Réduire l’activité",
        "zh": "收起活动", "ja": "アクティビティを折りたたむ",
        "de": "Aktivität reduzieren", "es": "Contraer actividad",
    },
    "chat.thinking.stop": {
        "en": "Stop", "fr": "Arrêter", "zh": "停止", "ja": "停止",
        "de": "Stopp", "es": "Detener",
    },
    "chat.stop_failed": {
        "en": "Couldn't stop this turn. Try again.",
        "fr": "Impossible d’arrêter ce tour. Réessaie.",
    },
    "chat.stopped": {
        "en": "OSIA stopped this turn.",
        "fr": "OSIA s’est arrêté.",
        "zh": "OSIA 已停止本轮。",
        "ja": "OSIA はこのターンを停止しました。",
        "de": "OSIA hat diesen Durchlauf gestoppt.",
        "es": "OSIA detuvo este turno.",
    },
    "chat.status_cancelled_proven": {
        "en": "The action was cancelled before any effect was confirmed.",
        "fr": "L’action a été annulée avant tout effet confirmé.",
        "zh": "操作已在确认产生任何效果之前取消。",
        "ja": "効果が確認される前に操作がキャンセルされました。",
        "de": "Die Aktion wurde abgebrochen, bevor eine Wirkung bestätigt wurde.",
        "es": "La acción se canceló antes de confirmar cualquier efecto.",
    },
    "chat.status_outcome_unknown": {
        "en": "A prior action has an unknown outcome. Automatic continuation is blocked.",
        "fr": "Le résultat d’une action précédente est inconnu. La poursuite automatique est bloquée.",
        "zh": "先前操作的结果未知。自动继续已被阻止。",
        "ja": "以前の操作結果が不明です。自動続行はブロックされています。",
        "de": "Das Ergebnis einer früheren Aktion ist unbekannt. Automatische Fortsetzung ist blockiert.",
        "es": "El resultado de una acción anterior es desconocido. La continuación automática está bloqueada.",
    },
    "chat.tool_action_starting": {
        "en": "Starting the action…", "fr": "Démarrage de l’action…",
        "zh": "正在启动操作…", "ja": "操作を開始しています…",
        "de": "Aktion wird gestartet…", "es": "Iniciando la acción…",
    },
    "chat.tool_action_in_progress": {
        "en": "Action in progress…", "fr": "Action en cours…",
        "zh": "操作正在进行…", "ja": "操作を実行中…",
        "de": "Aktion läuft…", "es": "Acción en curso…",
    },
    "chat.tool_waiting": {
        "en": "Waiting to verify the result…",
        "fr": "En attente de vérification du résultat…",
        "zh": "正在等待验证结果…", "ja": "結果の確認を待っています…",
        "de": "Warten auf die Ergebnisprüfung…",
        "es": "Esperando para verificar el resultado…",
    },
    "chat.tool_verifying": {
        "en": "Verifying the result…", "fr": "Vérification du résultat…",
        "zh": "正在验证结果…", "ja": "結果を確認しています…",
        "de": "Ergebnis wird geprüft…", "es": "Verificando el resultado…",
    },
    "chat.tool_resuming": {
        "en": "Resuming the conversation…",
        "fr": "Reprise de la conversation…",
        "zh": "正在恢复对话…", "ja": "会話を再開しています…",
        "de": "Unterhaltung wird fortgesetzt…",
        "es": "Reanudando la conversación…",
    },
    "chat.tool_cancelling": {
        "en": "Cancellation requested; checking the outcome…",
        "fr": "Annulation demandée ; vérification du résultat…",
        "zh": "已请求取消；正在确认结果…",
        "ja": "キャンセルを要求しました。結果を確認しています…",
        "de": "Abbruch angefordert; Ergebnis wird geprüft…",
        "es": "Cancelación solicitada; verificando el resultado…",
    },
    "chat.tool_command_limit": {
        "en": "While waiting, use a short status, resume, or cancel command.",
        "fr": "Pendant l’attente, utilisez une courte commande de statut, reprise ou annulation.",
        "zh": "等待期间，请使用简短的状态、继续或取消命令。",
        "ja": "待機中は、短い状態確認・再開・キャンセル命令を使用してください。",
        "de": "Verwenden Sie während des Wartens einen kurzen Status-, Fortsetzungs- oder Abbruchbefehl.",
        "es": "Durante la espera, usa un comando breve de estado, reanudación o cancelación.",
    },
    # — Conversations panel —
    "conversations.title": {
        "en": "Conversations",
        "fr": "Conversations",
        "zh": "对话",
        "ja": "会話",
        "de": "Unterhaltungen",
        "es": "Conversaciones",
    },
    "conversations.new_chat": {
        "en": "New chat",
        "fr": "Nouveau chat",
        "zh": "新聊天",
        "ja": "新しいチャット",
        "de": "Neuer Chat",
        "es": "Nuevo chat",
    },
    "conversations.new_conversation": {
        "en": "New conversation",
        "fr": "Nouvelle conversation",
        "zh": "新对话",
        "ja": "新しい会話",
        "de": "Neue Unterhaltung",
        "es": "Nueva conversación",
    },
    "conversations.new_chat_confirm": {
        "en": "New chat started",
        "fr": "Nouvelle conversation démarrée",
        "zh": "已开始新对话",
        "ja": "新しいチャットを開始しました",
        "de": "Neues Gespräch gestartet",
        "es": "Nueva conversación iniciada",
    },
    "conversations.msg_count": {
        "en": "{count} msg",
        "fr": "{count} msg",
        "zh": "{count} 条",
        "ja": "{count} 件",
        "de": "{count} Nachr.",
        "es": "{count} msj",
    },
    "conversations.open": {
        "en": "Open",
        "fr": "Ouvrir",
        "zh": "打开",
        "ja": "開く",
        "de": "Öffnen",
        "es": "Abrir",
    },
    "conversations.rename": {
        "en": "Rename",
        "fr": "Renommer",
        "zh": "重命名",
        "ja": "名前を変更",
        "de": "Umbenennen",
        "es": "Renombrar",
    },
    "conversations.delete": {
        "en": "Delete conversation",
        "fr": "Supprimer la conversation",
        "zh": "删除对话",
        "ja": "会話を削除",
        "de": "Unterhaltung löschen",
        "es": "Eliminar conversación",
    },
    "conversations.rename_title": {
        "en": "Rename conversation",
        "fr": "Renommer la conversation",
        "zh": "重命名对话",
        "ja": "会話の名前を変更",
        "de": "Unterhaltung umbenennen",
        "es": "Renombrar conversación",
    },
    "conversations.rename_prompt": {
        "en": "New name:",
        "fr": "Nouveau nom :",
        "zh": "新名称：",
        "ja": "新しい名前：",
        "de": "Neuer Name:",
        "es": "Nuevo nombre:",
    },
    "conversations.create_folder": {
        "en": "Create project", "fr": "Créer un projet", "zh": "创建项目",
        "ja": "プロジェクトを作成", "de": "Projekt erstellen", "es": "Crear proyecto",
    },
    "conversations.folder_name": {
        "en": "Project name:", "fr": "Nom du projet :", "zh": "项目名称：",
        "ja": "プロジェクト名：", "de": "Projektname:", "es": "Nombre del proyecto:",
    },
    "conversations.rename_folder": {
        "en": "Rename project", "fr": "Renommer le projet", "zh": "重命名项目",
        "ja": "プロジェクト名を変更", "de": "Projekt umbenennen", "es": "Renombrar proyecto",
    },
    "conversations.more_actions": {
        "en": "More conversation actions", "fr": "Plus d’actions sur les discussions",
        "zh": "更多对话操作", "ja": "会話のその他の操作",
        "de": "Weitere Chat-Aktionen", "es": "Más acciones de conversación",
    },
    "conversations.folder_settings": {
        "en": "Project settings", "fr": "Paramètres du projet", "zh": "项目设置",
        "ja": "プロジェクト設定", "de": "Projekteinstellungen", "es": "Ajustes del proyecto",
    },
    "conversations.delete_project": {
        "en": "Delete project", "fr": "Supprimer le projet", "zh": "删除项目",
        "ja": "プロジェクトを削除", "de": "Projekt löschen", "es": "Eliminar proyecto",
    },
    "conversations.delete_project_confirm": {
        "en": "Delete project “{name}” and its {count} conversations? This action is permanent.",
        "fr": "Supprimer le projet « {name} » et ses {count} conversations ? Cette action est définitive.",
        "zh": "删除项目“{name}”及其中的 {count} 个对话？此操作无法撤销。",
        "ja": "プロジェクト「{name}」とその {count} 件の会話を削除しますか？この操作は取り消せません。",
        "de": "Projekt „{name}“ und seine {count} Unterhaltungen löschen? Diese Aktion ist endgültig.",
        "es": "¿Eliminar el proyecto «{name}» y sus {count} conversaciones? Esta acción es permanente.",
    },
    "conversations.delete_project_confirm_one": {
        "en": "Delete project “{name}” and its 1 conversation? This action is permanent.",
        "fr": "Supprimer le projet « {name} » et sa conversation ? Cette action est définitive.",
        "zh": "删除项目“{name}”及其中的 1 个对话？此操作无法撤销。",
        "ja": "プロジェクト「{name}」とその 1 件の会話を削除しますか？この操作は取り消せません。",
        "de": "Projekt „{name}“ und seine 1 Unterhaltung löschen? Diese Aktion ist endgültig.",
        "es": "¿Eliminar el proyecto «{name}» y su conversación? Esta acción es permanente.",
    },
    "conversations.allow_folder_context": {
        "en": "Allow OSIA to use other conversations in this project as context",
        "fr": "Autoriser OSIA à utiliser les autres conversations de ce projet comme contexte",
        "zh": "允许 OSIA 使用此项目中的其他对话作为上下文",
        "ja": "OSIA がこのプロジェクト内の他の会話をコンテキストとして使用することを許可",
        "de": "OSIA erlauben, andere Unterhaltungen in diesem Projekt als Kontext zu verwenden",
        "es": "Permitir que OSIA use otras conversaciones de este proyecto como contexto",
    },
    "conversations.move_to_folder": {
        "en": "Move to project", "fr": "Déplacer vers un projet", "zh": "移动到项目",
        "ja": "プロジェクトへ移動", "de": "In Projekt verschieben", "es": "Mover a proyecto",
    },
    "conversations.remove_from_project": {
        "en": "Remove from project", "fr": "Retirer du projet", "zh": "从项目中移除",
        "ja": "プロジェクトから外す", "de": "Aus Projekt entfernen", "es": "Quitar del proyecto",
    },
    "conversations.projects": {
        "en": "Projects", "fr": "Projets", "zh": "项目",
        "ja": "プロジェクト", "de": "Projekte", "es": "Proyectos",
    },
    "conversations.ungrouped": {
        "en": "Ungrouped conversations", "fr": "Conversations non classées", "zh": "未归入项目的对话",
        "ja": "プロジェクト外の会話", "de": "Nicht zugeordnete Unterhaltungen", "es": "Conversaciones sin proyecto",
    },
    "conversations.move_folder_up": {
        "en": "Move project up", "fr": "Monter le projet", "zh": "上移项目",
        "ja": "プロジェクトを上へ", "de": "Projekt nach oben", "es": "Subir proyecto",
    },
    "conversations.move_folder_down": {
        "en": "Move project down", "fr": "Descendre le projet", "zh": "下移项目",
        "ja": "プロジェクトを下へ", "de": "Projekt nach unten", "es": "Bajar proyecto",
    },
    "conversations.delete_all_ungrouped": {
        "en": "Delete conversations outside projects",
        "fr": "Supprimer les conversations hors projets",
        "zh": "删除项目外的对话", "ja": "プロジェクト外の会話を削除",
        "de": "Unterhaltungen außerhalb von Projekten löschen",
        "es": "Eliminar conversaciones fuera de proyectos",
    },
    "conversations.bulk_delete_title": {
        "en": "Permanently delete conversations outside projects?",
        "fr": "Supprimer définitivement les conversations hors projets ?",
        "zh": "永久删除项目外的对话？", "ja": "プロジェクト外の会話を完全に削除しますか？",
        "de": "Unterhaltungen außerhalb von Projekten dauerhaft löschen?",
        "es": "¿Eliminar definitivamente las conversaciones fuera de proyectos?",
    },
    "conversations.bulk_delete_confirm": {
        "en": "{count} conversations outside projects will be permanently deleted. Conversations inside projects and all projects are preserved. Type {phrase} to confirm:",
        "fr": "{count} conversations hors projets seront supprimées définitivement. Les conversations dans les projets et tous les projets seront conservés. Saisissez {phrase} pour confirmer :",
        "zh": "将永久删除项目外的 {count} 个对话。项目内的对话和所有项目都会保留。输入 {phrase} 以确认：",
        "ja": "プロジェクト外の会話 {count} 件を完全に削除します。プロジェクト内の会話とすべてのプロジェクトは保持されます。確認するには {phrase} と入力してください：",
        "de": "{count} Unterhaltungen außerhalb von Projekten werden dauerhaft gelöscht. Unterhaltungen in Projekten und alle Projekte bleiben erhalten. Geben Sie zur Bestätigung {phrase} ein:",
        "es": "Se eliminarán permanentemente {count} conversaciones fuera de proyectos. Se conservarán las conversaciones dentro de proyectos y todos los proyectos. Escribe {phrase} para confirmar:",
    },
    "conversations.bulk_delete_none": {
        "en": "There are no conversations outside projects to delete.",
        "fr": "Aucune conversation hors projets à supprimer.",
        "zh": "没有可删除的项目外对话。", "ja": "削除できるプロジェクト外の会話はありません。",
        "de": "Es gibt keine Unterhaltungen außerhalb von Projekten zu löschen.",
        "es": "No hay conversaciones fuera de proyectos para eliminar.",
    },
    "conversations.delete_failed": {
        "en": "The conversation could not be deleted. Please try again.",
        "fr": "La conversation n’a pas pu être supprimée. Réessayez.",
        "zh": "无法删除此对话，请重试。", "ja": "会話を削除できませんでした。もう一度お試しください。",
        "de": "Die Unterhaltung konnte nicht gelöscht werden. Bitte erneut versuchen.",
        "es": "No se pudo eliminar la conversación. Inténtalo de nuevo.",
    },
    "conversations.delete_missing": {
        "en": "This conversation is no longer in storage. The list has been refreshed.",
        "fr": "Cette conversation n’est plus enregistrée. La liste a été actualisée.",
        "zh": "此对话已不在存储中。列表已刷新。",
        "ja": "この会話は保存されていません。一覧を更新しました。",
        "de": "Diese Unterhaltung ist nicht mehr gespeichert. Die Liste wurde aktualisiert.",
        "es": "Esta conversación ya no está guardada. Se ha actualizado la lista.",
    },
    "conversations.delete_identity_conflict": {
        "en": "The stored conversation ID is ambiguous. No file was deleted.",
        "fr": "L’identifiant enregistré est ambigu. Aucun fichier n’a été supprimé.",
        "zh": "存储中的对话 ID 不明确。未删除任何文件。",
        "ja": "保存された会話 ID が曖昧です。ファイルは削除されていません。",
        "de": "Die gespeicherte Unterhaltungs-ID ist mehrdeutig. Es wurde keine Datei gelöscht.",
        "es": "El ID guardado de la conversación es ambiguo. No se eliminó ningún archivo.",
    },
    "conversations.delete_in_progress": {
        "en": "A conversation deletion is already in progress.",
        "fr": "Une suppression de conversation est déjà en cours.",
        "zh": "对话删除正在进行中。", "ja": "会話の削除を処理中です。",
        "de": "Eine Unterhaltungs-Löschung läuft bereits.",
        "es": "Ya hay una eliminación de conversación en curso.",
    },
    "conversations.delete_busy": {
        "en": "This conversation has an active turn. Stop it before deleting.",
        "fr": "Cette conversation a une action en cours. Arrêtez-la avant de supprimer.",
        "zh": "此对话仍有正在进行的操作。请先停止再删除。",
        "ja": "この会話では処理が進行中です。停止してから削除してください。",
        "de": "In dieser Unterhaltung läuft noch ein Vorgang. Beenden Sie ihn vor dem Löschen.",
        "es": "Esta conversación tiene una tarea en curso. Deténgala antes de eliminarla.",
    },
    "conversations.bulk_delete_busy": {
        "en": "{count} conversations have active turns. Stop them before deleting conversations outside projects.",
        "fr": "{count} conversations ont une action en cours. Arrêtez-les avant de supprimer les conversations hors projets.",
        "zh": "{count} 个对话仍有正在进行的操作。请先停止，再删除项目外的对话。",
        "ja": "{count} 件の会話で処理が進行中です。停止してからプロジェクト外の会話を削除してください。",
        "de": "In {count} Unterhaltungen laufen noch Vorgänge. Beenden Sie diese, bevor Sie Unterhaltungen außerhalb von Projekten löschen.",
        "es": "Hay tareas en curso en {count} conversaciones. Deténgalas antes de eliminar las conversaciones fuera de proyectos.",
    },
    # — Model panel (two-level picker) —
    "models.title": {
        "en": "Models",
        "fr": "Modèles",
        "zh": "模型",
        "ja": "モデル",
        "de": "Modelle",
        "es": "Modelos",
    },
    "models.choose_provider_sub": {
        "en": "Choose a provider to see its models.",
        "fr": "Choisissez un fournisseur pour voir ses modèles.",
        "zh": "选择一个提供商以查看其模型。",
        "ja": "プロバイダーを選択してそのモデルを表示します。",
        "de": "Wählen Sie einen Anbieter, um seine Modelle anzuzeigen.",
        "es": "Elige un proveedor para ver sus modelos.",
    },
    "models.account_checking": {
        "en": "Checking ChatGPT account models…",
        "fr": "Vérification des modèles du compte ChatGPT…",
    },
    "models.account_connect_required": {
        "en": "Connect ChatGPT in Settings to use account models.",
        "fr": "Connectez ChatGPT dans les réglages pour utiliser les modèles du compte.",
    },
    "models.account_unavailable": {
        "en": "ChatGPT account models are temporarily unavailable.",
        "fr": "Les modèles du compte ChatGPT sont temporairement indisponibles.",
    },
    "models.local_not_served": {"en": "Installed, unavailable in local server", "fr": "Installé, indisponible sur le serveur local", "zh": "已安装，本地服务器不可用", "ja": "インストール済み・ローカルサーバーでは利用不可", "de": "Installiert, auf lokalem Server nicht verfügbar", "es": "Instalado, no disponible en el servidor local"},
    "models.openrouter_search": {"en": "Search OpenRouter models…", "fr": "Rechercher un modèle OpenRouter…", "zh": "搜索 OpenRouter 模型…", "ja": "OpenRouter のモデルを検索…", "de": "OpenRouter-Modelle suchen…", "es": "Buscar modelos de OpenRouter…"},
    "models.openrouter_no_match": {"en": "No matching models", "fr": "Aucun modèle correspondant", "zh": "没有匹配的模型", "ja": "一致するモデルがありません", "de": "Keine passenden Modelle", "es": "No hay modelos que coincidan"},
    "models.openrouter_more": {"en": "Show more models ({count} left)", "fr": "Afficher plus de modèles ({count} restants)", "zh": "显示更多模型（剩余 {count} 个）", "ja": "さらに表示（残り {count} 件）", "de": "Weitere Modelle anzeigen ({count} übrig)", "es": "Mostrar más modelos (quedan {count})"},
    "models.openrouter_images": {"en": "Accepts images", "fr": "Accepte les images", "zh": "接受图像", "ja": "画像入力に対応", "de": "Akzeptiert Bilder", "es": "Acepta imágenes"},
    "models.openrouter_tools": {"en": "Native tool calling", "fr": "Appels d’outils natifs", "zh": "原生工具调用", "ja": "ネイティブツール呼び出し", "de": "Native Werkzeugaufrufe", "es": "Llamadas nativas a herramientas"},
    "models.pick_model_sub": {
        "en": "Pick the model OSIA will use for new messages.",
        "fr": "Choisissez le modèle qu'OSIA utilisera pour les nouveaux messages.",
        "zh": "选择 OSIA 用于新消息的模型。",
        "ja": "OSIA が新しいメッセージに使用するモデルを選択します。",
        "de": "Wählen Sie das Modell, das OSIA für neue Nachrichten verwendet.",
        "es": "Elige el modelo que OSIA usará para los nuevos mensajes.",
    },
    "models.none_for_provider": {
        "en": "No models available for this provider.",
        "fr": "Aucun modèle disponible pour ce fournisseur.",
        "zh": "此提供商没有可用的模型。",
        "ja": "このプロバイダーには利用可能なモデルがありません。",
        "de": "Keine Modelle für diesen Anbieter verfügbar.",
        "es": "No hay modelos disponibles para este proveedor.",
    },
    "models.back": {
        "en": "Back",
        "fr": "Retour",
        "zh": "返回",
        "ja": "戻る",
        "de": "Zurück",
        "es": "Atrás",
    },
    "models.use": {
        "en": "Use",
        "fr": "Utiliser",
        "zh": "使用",
        "ja": "使用",
        "de": "Verwenden",
        "es": "Usar",
    },
    "models.active": {
        "en": "Active",
        "fr": "Actif",
        "zh": "使用中",
        "ja": "使用中",
        "de": "Aktiv",
        "es": "Activo",
    },
    "models.count_one": {
        "en": "{count} model",
        "fr": "{count} modèle",
        "zh": "{count} 个模型",
        "ja": "{count} モデル",
        "de": "{count} Modell",
        "es": "{count} modelo",
    },
    "models.count_other": {
        "en": "{count} models",
        "fr": "{count} modèles",
        "zh": "{count} 个模型",
        "ja": "{count} モデル",
        "de": "{count} Modelle",
        "es": "{count} modelos",
    },
    # -- Reasoning controls (Settings > Models) --
    "settings.reasoning": {
        "en": "Reasoning",
        "fr": "Raisonnement",
        "zh": "\u63a8\u7406",
        "ja": "\u63a8\u8ad6",
        "de": "Schlussfolgern",
        "es": "Razonamiento",
    },
    "reasoning.default_reasoning": {
        "en": "Default reasoning",
        "fr": "Raisonnement par d\u00e9faut",
        "zh": "\u9ed8\u8ba4\u63a8\u7406",
        "ja": "\u65e2\u5b9a\u306e\u63a8\u8ad6",
        "de": "Standard-Schlussfolgern",
        "es": "Razonamiento predeterminado",
    },
    "reasoning.provider_default": {
        "en": "Provider default",
        "fr": "D\u00e9faut du fournisseur",
        "zh": "\u63d0\u4f9b\u5546\u9ed8\u8ba4\u503c",
        "ja": "\u30d7\u30ed\u30d0\u30a4\u30c0\u30fc\u65e2\u5b9a",
        "de": "Anbieterstandard",
        "es": "Predeterminado del proveedor",
    },
    "reasoning.model_override": {
        "en": "Model override",
        "fr": "Remplacement du mod\u00e8le",
        "zh": "\u6a21\u578b\u8986\u76d6",
        "ja": "\u30e2\u30c7\u30eb\u4e0a\u66f8\u304d",
        "de": "Modell\u00fcberschreibung",
        "es": "Anulaci\u00f3n del modelo",
    },
    "reasoning.auto": {
        "en": "Auto",
        "fr": "Auto",
        "zh": "\u81ea\u52a8",
        "ja": "\u81ea\u52d5",
        "de": "Auto",
        "es": "Auto",
    },
    "reasoning.off": {
        "en": "Off",
        "fr": "D\u00e9sactiv\u00e9",
        "zh": "\u5173\u95ed",
        "ja": "\u30aa\u30d5",
        "de": "Aus",
        "es": "Desactivado",
    },
    "reasoning.low": {
        "en": "Low",
        "fr": "Faible",
        "zh": "\u4f4e",
        "ja": "\u4f4e",
        "de": "Niedrig",
        "es": "Bajo",
    },
    "reasoning.medium": {
        "en": "Medium",
        "fr": "Moyen",
        "zh": "\u4e2d",
        "ja": "\u4e2d",
        "de": "Mittel",
        "es": "Medio",
    },
    "reasoning.high": {
        "en": "High",
        "fr": "\u00c9lev\u00e9",
        "zh": "\u9ad8",
        "ja": "\u9ad8",
        "de": "Hoch",
        "es": "Alto",
    },
    "reasoning.not_supported_for_model": {
        "en": "Not supported for this model",
        "fr": "Non pris en charge pour ce mod\u00e8le",
        "zh": "\u6b64\u6a21\u578b\u4e0d\u652f\u6301",
        "ja": "\u3053\u306e\u30e2\u30c7\u30eb\u3067\u306f\u672a\u5bfe\u5fdc",
        "de": "F\u00fcr dieses Modell nicht unterst\u00fctzt",
        "es": "No compatible con este modelo",
    },
    "reasoning.use_provider_default": {
        "en": "Use provider default",
        "fr": "Utiliser le d\u00e9faut du fournisseur",
        "zh": "\u4f7f\u7528\u63d0\u4f9b\u5546\u9ed8\u8ba4\u503c",
        "ja": "\u30d7\u30ed\u30d0\u30a4\u30c0\u30fc\u65e2\u5b9a\u3092\u4f7f\u7528",
        "de": "Anbieterstandard verwenden",
        "es": "Usar predeterminado del proveedor",
    },
    "reasoning.let_osia_choose": {
        "en": "Let OSIA choose",
        "fr": "Laisser OSIA choisir",
        "zh": "\u8ba9 OSIA \u9009\u62e9",
        "ja": "OSIA \u306b\u4efb\u305b\u308b",
        "de": "OSIA w\u00e4hlen lassen",
        "es": "Dejar que OSIA elija",
    },
    "reasoning.thinking": {
        "en": "Thinking",
        "fr": "Pens\u00e9e",
        "zh": "\u601d\u8003",
        "ja": "\u601d\u8003",
        "de": "Denken",
        "es": "Pensamiento",
    },
    "reasoning.default": {
        "en": "Default",
        "fr": "D\u00e9faut",
        "zh": "\u9ed8\u8ba4",
        "ja": "\u30c7\u30d5\u30a9\u30eb\u30c8",
        "de": "Standard",
        "es": "Predeterminado",
    },
    "reasoning.minimal": {
        "en": "Minimal",
        "fr": "Minimal",
        "zh": "\u6700\u5c0f",
        "ja": "\u6700\u5c0f",
        "de": "Minimal",
        "es": "M\u00ednimo",
    },
    "reasoning.normal": {
        "en": "Normal",
        "fr": "Normal",
        "zh": "\u6b63\u5e38",
        "ja": "\u6a19\u6e96",
        "de": "Normal",
        "es": "Normal",
    },
    "reasoning.max": {
        "en": "Max",
        "fr": "Max",
        "zh": "\u6700\u5927",
        "ja": "\u6700\u5927",
        "de": "Max",
        "es": "M\u00e1ximo",
    },
    "reasoning.xhigh": {
        "en": "Extra high",
        "fr": "Tr\u00e8s \u00e9lev\u00e9",
        "zh": "\u8d85\u9ad8",
        "ja": "\u6700\u9ad8",
        "de": "Extra hoch",
        "es": "Muy alto",
    },
    "reasoning.not_supported": {
        "en": "Not supported",
        "fr": "Non pris en charge",
        "zh": "\u4e0d\u652f\u6301",
        "ja": "\u672a\u5bfe\u5fdc",
        "de": "Nicht unterst\u00fctzt",
        "es": "No compatible",
    },
    "reasoning.tooltip": {
        "en": "Choose reasoning for this model",
        "fr": "Choisir le raisonnement pour ce mod\u00e8le",
        "zh": "\u4e3a\u6b64\u6a21\u578b\u9009\u62e9\u63a8\u7406\u7ea7\u522b",
        "ja": "\u3053\u306e\u30e2\u30c7\u30eb\u306e\u63a8\u8ad6\u30ec\u30d9\u30eb\u3092\u9078\u629e",
        "de": "Schlussfolgern f\u00fcr dieses Modell w\u00e4hlen",
        "es": "Elegir razonamiento para este modelo",
    },
    "reasoning.current_level": {
        "en": "Reasoning: {level}",
        "fr": "Raisonnement : {level}",
        "zh": "\u63a8\u7406\uff1a{level}",
        "ja": "\u63a8\u8ad6: {level}",
        "de": "Schlussfolgern: {level}",
        "es": "Razonamiento: {level}",
    },
    # -- Settings panel header --
    "settings.title": {
        "en": "Settings",
        "fr": "Paramètres",
        "zh": "设置",
        "ja": "設定",
        "de": "Einstellungen",
        "es": "Ajustes",
    },
    # — Settings category nav (WOR-48 P2 master-detail) —
    "theme.section": {
        "en": "Themes",
        "fr": "Th\u00e8mes",
        "zh": "\u4e3b\u9898",
        "ja": "\u30c6\u30fc\u30de",
        "de": "Themen",
        "es": "Temas",
    },
    "theme.section_sub": {
        "en": "Color palette for the PC interface",
        "fr": "Palette de couleurs de l'interface PC",
        "zh": "PC \u754c\u9762\u7684\u989c\u8272\u65b9\u6848",
        "ja": "PC \u30a4\u30f3\u30bf\u30fc\u30d5\u30a7\u30fc\u30b9\u306e\u30ab\u30e9\u30fc\u30d1\u30ec\u30c3\u30c8",
        "de": "Farbpalette der PC-Oberfl\u00e4che",
        "es": "Paleta de colores de la interfaz de PC",
    },
    "theme.section_desc": {
        "en": "Applied immediately and kept for the next OSIA restart.",
        "fr": "Appliqu\u00e9 imm\u00e9diatement et conserv\u00e9 au prochain d\u00e9marrage d'OSIA.",
        "zh": "\u7acb\u5373\u5e94\u7528\uff0c\u5e76\u5728 OSIA \u4e0b\u6b21\u542f\u52a8\u65f6\u4fdd\u7559\u3002",
        "ja": "\u3059\u3050\u306b\u9069\u7528\u3055\u308c\u3001\u6b21\u56de\u306e OSIA \u8d77\u52d5\u6642\u306b\u3082\u4fdd\u6301\u3055\u308c\u307e\u3059\u3002",
        "de": "Wird sofort angewendet und beim n\u00e4chsten OSIA-Start beibehalten.",
        "es": "Se aplica al instante y se conserva al reiniciar OSIA.",
    },
    "theme.osia": {
        "en": "OSIA Violet", "fr": "Violet OSIA", "zh": "OSIA \u7d2b",
        "ja": "OSIA \u30d0\u30a4\u30aa\u30ec\u30c3\u30c8", "de": "OSIA Violett", "es": "Violeta OSIA",
    },
    "theme.azure": {
        "en": "Azure", "fr": "Azur", "zh": "\u5929\u84dd", "ja": "\u30a2\u30ba\u30fc\u30eb",
        "de": "Azurblau", "es": "Azur",
    },
    "theme.emerald": {
        "en": "Emerald", "fr": "\u00c9meraude", "zh": "\u7fe1\u7fe0", "ja": "\u30a8\u30e1\u30e9\u30eb\u30c9",
        "de": "Smaragd", "es": "Esmeralda",
    },
    "theme.rose": {
        "en": "Rose", "fr": "Rose", "zh": "\u73ab\u7470", "ja": "\u30ed\u30fc\u30ba",
        "de": "Ros\u00e9", "es": "Rosa",
    },
    "theme.amber": {
        "en": "Amber", "fr": "Ambre", "zh": "\u7425\u73c0", "ja": "\u30a2\u30f3\u30d0\u30fc",
        "de": "Bernstein", "es": "\u00c1mbar",
    },
    "theme.neutral": {
        "en": "Neutral", "fr": "Neutre", "zh": "\u4e2d\u6027", "ja": "\u30cb\u30e5\u30fc\u30c8\u30e9\u30eb",
        "de": "Neutral", "es": "Neutro",
    },
    "settings.cat.general": {
        "en": "General",
        "fr": "Général",
        "zh": "常规",
        "ja": "一般",
        "de": "Allgemein",
        "es": "General",
    },
    "settings.cat.ai": {
        "en": "AI & Providers",
        "fr": "IA & Providers",
        "zh": "AI 与提供商",
        "ja": "AI とプロバイダー",
        "de": "KI & Anbieter",
        "es": "IA y proveedores",
    },
    "settings.cat.models": {
        "en": "Models",
        "fr": "Mod\u00e8les",
        "zh": "\u6a21\u578b",
        "ja": "\u30e2\u30c7\u30eb",
        "de": "Modelle",
        "es": "Modelos",
    },
    "settings.cat.voice": {
        "en": "Voice",
        "fr": "Voix",
        "zh": "语音",
        "ja": "音声",
        "de": "Stimme",
        "es": "Voz",
    },
    "settings.cat.wake": {
        "en": "Wake word",
        "fr": "Mot d'activation",
        "zh": "唤醒词",
        "ja": "ウェイクワード",
        "de": "Aktivierungswort",
        "es": "Palabra de activación",
    },
    "settings.cat.mobile": {
        "en": "Connection / Mobile",
        "fr": "Connexion / Mobile",
        "zh": "连接 / 移动",
        "ja": "接続 / モバイル",
        "de": "Verbindung / Mobil",
        "es": "Conexión / Móvil",
    },
    "settings.cat.advanced": {
        "en": "Advanced",
        "fr": "Avancé",
        "zh": "高级",
        "ja": "詳細",
        "de": "Erweitert",
        "es": "Avanzado",
    },
    # ── Local Memory (WOR-89) ───────────────────────────────────────────────
    "settings.cat.memory": {
        "en": "Memory",
        "fr": "Mémoire",
    },
    "settings.memory": {
        "en": "Memory",
        "fr": "Mémoire",
    },
    "settings.memory_sub": {
        "en": "Local memories",
        "fr": "Mémoires locales",
    },
    "settings.memory_desc": {
        "en": "Local memories OSIA uses to personalize actions and responses.",
        "fr": "Souvenirs locaux qu'OSIA utilise pour personnaliser ses actions et ses réponses.",
    },
    "settings.memory_refresh": {
        "en": "Refresh",
        "fr": "Actualiser",
    },
    "settings.memory_edit": {
        "en": "Edit",
        "fr": "Modifier",
    },
    "settings.memory_delete": {
        "en": "Delete",
        "fr": "Supprimer",
    },
    "settings.memory_clear_all": {
        "en": "Clear all",
        "fr": "Tout effacer",
    },
    "settings.memory_empty": {
        "en": "No memories yet",
        "fr": "Aucun souvenir pour l'instant",
    },
    "settings.memory_saved": {
        "en": "Memory saved",
        "fr": "Souvenir enregistré",
    },
    "settings.memory_deleted": {
        "en": "Memory deleted",
        "fr": "Souvenir supprimé",
    },
    "settings.memory_cleared": {
        "en": "Memory cleared",
        "fr": "Mémoire effacée",
    },
    "settings.memory_save_failed": {
        "en": "Save failed{error}",
        "fr": "Échec de l'enregistrement{error}",
    },
    "settings.memory_delete_failed": {
        "en": "Delete failed",
        "fr": "Échec de la suppression",
    },
    "settings.memory_delete_title": {
        "en": "Delete memory",
        "fr": "Supprimer le souvenir",
    },
    "settings.memory_delete_confirm": {
        "en": "Delete this memory?",
        "fr": "Supprimer ce souvenir ?",
    },
    "settings.memory_clear_title": {
        "en": "Clear memory",
        "fr": "Effacer la mémoire",
    },
    "settings.memory_clear_confirm": {
        "en": "Clear all local OSIA memories? This cannot be undone.",
        "fr": "Effacer tous les souvenirs locaux d'OSIA ? Cette action est irréversible.",
    },
    "settings.memory_edit_title": {
        "en": "Edit memory",
        "fr": "Modifier le souvenir",
    },
    "settings.memory_field_title": {
        "en": "Title",
        "fr": "Titre",
    },
    "settings.memory_field_key": {
        "en": "Key",
        "fr": "Clé",
    },
    "settings.memory_field_type": {
        "en": "Type",
        "fr": "Type",
    },
    "settings.memory_field_category": {
        "en": "Category",
        "fr": "Catégorie",
    },
    "settings.memory_field_value_kind": {
        "en": "Value kind",
        "fr": "Type de valeur",
    },
    "settings.memory_field_value": {
        "en": "Value",
        "fr": "Valeur",
    },
    # ── MCP / Connectors (WOR-44) ───────────────────────────────────────────
    "settings.cat.mcp": {
        "en": "MCP / Connectors",
        "fr": "MCP / Connecteurs",
        "zh": "MCP / 连接器",
        "ja": "MCP / コネクタ",
        "de": "MCP / Konnektoren",
        "es": "MCP / Conectores",
    },
    "settings.mcp": {
        "en": "MCP / Connectors",
        "fr": "MCP / Connecteurs",
        "zh": "MCP / 连接器",
        "ja": "MCP / コネクタ",
        "de": "MCP / Konnektoren",
        "es": "MCP / Conectores",
    },
    "settings.mcp_sub": {
        "en": "Connect external tools, services, and native integrations.",
        "fr": "Connectez des outils, services et intégrations natives.",
        "zh": "连接外部工具、服务和原生集成。",
        "ja": "外部ツール、サービス、ネイティブ連携を接続します。",
        "de": "Externe Tools, Dienste und native Integrationen verbinden.",
        "es": "Conecta herramientas, servicios e integraciones nativas.",
    },
    "settings.mcp_desc": {
        "en": "Connectors expose tools OSIA can use — search the web, read mail, manage repos and more. Some are MCP servers; others are native OSIA integrations. Connected tools become available to OSIA with the same safety as built-in tools.",
        "fr": "Les connecteurs exposent des outils qu'OSIA peut utiliser — chercher sur le web, lire les e-mails, gérer des dépôts, etc. Certains sont des serveurs MCP ; d'autres sont des intégrations natives OSIA. Les outils connectés deviennent disponibles avec la même sécurité que les outils intégrés.",
        "zh": "连接器提供 OSIA 可使用的工具 — 网络搜索、读取邮件、管理仓库等。有些是 MCP 服务器，有些是 OSIA 原生集成。已连接的工具将以与内置工具相同的安全性提供给 OSIA。",
        "ja": "コネクタは OSIA が使えるツール（ウェブ検索、メール読み取り、リポジトリ管理など）を提供します。一部は MCP サーバーで、その他は OSIA のネイティブ連携です。接続されたツールは組み込みツールと同じ安全性で利用可能になります。",
        "de": "Konnektoren stellen Werkzeuge bereit, die OSIA nutzen kann — Websuche, E-Mails lesen, Repos verwalten und mehr. Einige sind MCP-Server, andere native OSIA-Integrationen. Verbundene Werkzeuge stehen mit derselben Sicherheit wie integrierte Werkzeuge zur Verfügung.",
        "es": "Los conectores exponen herramientas que OSIA puede usar: buscar en la web, leer correo, gestionar repos y más. Algunos son servidores MCP; otros son integraciones nativas de OSIA. Las herramientas conectadas quedan disponibles con la misma seguridad que las integradas.",
    },
    "mcp.select_label": {
        "en": "Connector", "fr": "Connecteur", "zh": "连接器",
        "ja": "コネクタ", "de": "Konnektor", "es": "Conector",
    },
    "mcp.connect": {
        "en": "Connect", "fr": "Connecter", "zh": "连接",
        "ja": "接続", "de": "Verbinden", "es": "Conectar",
    },
    # WOR-44 Phase 5 (5-oauth-a): connect button for OAuth connectors (Linear).
    "mcp.connect_oauth": {
        "en": "Connect with OAuth", "fr": "Connecter via OAuth",
        "zh": "通过 OAuth 连接", "ja": "OAuth で接続",
        "de": "Mit OAuth verbinden", "es": "Conectar con OAuth",
    },
    "mcp.gmail_connect": {
        "en": "Connect Gmail", "fr": "Connecter Gmail",
        "zh": "连接 Gmail", "ja": "Gmail に接続",
        "de": "Gmail verbinden", "es": "Conectar Gmail",
    },
    "mcp.disconnect": {
        "en": "Disconnect", "fr": "Déconnecter", "zh": "断开",
        "ja": "切断", "de": "Trennen", "es": "Desconectar",
    },
    # WOR-97: abort an in-flight OAuth login (shown only while "connecting…").
    "mcp.cancel": {
        "en": "Cancel", "fr": "Annuler", "zh": "取消",
        "ja": "キャンセル", "de": "Abbrechen", "es": "Cancelar",
    },
    # WOR-98: switch account on a CONNECTED OAuth connector — revoke the grant
    # AND forget the DCR client so the next Connect re-runs DCR + a fresh login.
    "mcp.switch_account": {
        "en": "Switch account", "fr": "Changer de compte", "zh": "切换账户",
        "ja": "アカウントを切り替え", "de": "Konto wechseln", "es": "Cambiar de cuenta",
    },
    # WOR-100: Gmail/Drive stay connectable but the Google MCP gateway has a
    # server-side scope bug (#229) — a subtle badge + a tooltip that makes clear
    # it's Google's issue, not OSIA's.
    "mcp.badge_unavailable": {
        "en": "⚠ temporarily unavailable",
        "fr": "⚠ temporairement indisponible",
        "zh": "⚠ 暂时不可用",
        "ja": "⚠ 一時的に利用不可",
        "de": "⚠ vorübergehend nicht verfügbar",
        "es": "⚠ no disponible temporalmente",
    },
    "mcp.badge_readonly": {
        "en": "Read-only access",
        "fr": "Accès en lecture seule",
        "zh": "只读访问",
        "ja": "読み取り専用アクセス",
        "de": "Nur-Lese-Zugriff",
        "es": "Acceso de solo lectura",
    },
    "mcp.badge_compose": {
        "en": "Drafts + send enabled",
        "fr": "Brouillons + envoi actifs",
        "zh": "Drafts + send enabled",
        "ja": "Drafts + send enabled",
        "de": "Entwuerfe + Senden aktiviert",
        "es": "Borradores + envio activados",
    },
    "mcp.badge_modify": {
        "en": "Mailbox actions enabled",
        "fr": "Actions boite mail actives",
        "zh": "Mailbox actions enabled",
        "ja": "Mailbox actions enabled",
        "de": "Mailbox-Aktionen aktiviert",
        "es": "Acciones de buzon activadas",
    },
    "mcp.gmail_upgrade": {
        "en": "Elevate OSIA permissions",
        "fr": "Elever les permissions OSIA",
        "zh": "Elevate OSIA permissions",
        "ja": "Elevate OSIA permissions",
        "de": "OSIA-Berechtigungen erweitern",
        "es": "Elevar permisos de OSIA",
    },
    "mcp.gmail_upgrade_hint": {
        "en": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "fr": "Demande gmail.compose et gmail.modify pour creer/envoyer des brouillons et gerer lu/non lu ou les libelles. Les reglages d'ecriture gardent le controle. Pas de suppression, archive, spam ni pieces jointes.",
        "zh": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "ja": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "de": "Fordert gmail.compose und gmail.modify an, damit OSIA Entwuerfe senden und Lesestatus oder Labels verwalten kann. Schreib-Einstellungen steuern sensible Aktionen weiter. Kein Loeschen, Archiv, Spam oder Anhaenge.",
        "es": "Solicita gmail.compose y gmail.modify para crear/enviar borradores y gestionar estado de lectura o etiquetas. Los ajustes de escritura siguen controlando acciones sensibles. Sin borrar, archivar, spam ni adjuntos.",
    },
    "mcp.gmail_enable_mailbox": {
        "en": "Elevate OSIA permissions",
        "fr": "Elever les permissions OSIA",
        "zh": "Elevate OSIA permissions",
        "ja": "Elevate OSIA permissions",
        "de": "OSIA-Berechtigungen erweitern",
        "es": "Elevar permisos de OSIA",
    },
    "mcp.gmail_enable_mailbox_hint": {
        "en": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "fr": "Demande gmail.compose et gmail.modify pour creer/envoyer des brouillons et gerer lu/non lu ou les libelles. Les reglages d'ecriture gardent le controle. Pas de suppression, archive, spam ni pieces jointes.",
        "zh": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "ja": "Requests gmail.compose and gmail.modify so OSIA can create/send drafts and manage read-state or labels. Write settings still control sensitive actions. No delete, archive, spam, or attachments.",
        "de": "Fordert gmail.compose und gmail.modify an, damit OSIA Entwuerfe senden und Lesestatus oder Labels verwalten kann. Schreib-Einstellungen steuern sensible Aktionen weiter. Kein Loeschen, Archiv, Spam oder Anhaenge.",
        "es": "Solicita gmail.compose y gmail.modify para crear/enviar borradores y gestionar estado de lectura o etiquetas. Los ajustes de escritura siguen controlando acciones sensibles. Sin borrar, archivar, spam ni adjuntos.",
    },
    "mcp.gmail_hint": {
        "en": "Connect Gmail to let OSIA read and search your emails.",
        "fr": "Connectez Gmail pour permettre à OSIA de lire et rechercher vos e-mails.",
        "zh": "连接 Gmail，让 OSIA 读取和搜索你的邮件。",
        "ja": "Gmail に接続すると、OSIA がメールを読み取り検索できます。",
        "de": "Verbinden Sie Gmail, damit OSIA Ihre E-Mails lesen und durchsuchen kann.",
        "es": "Conecta Gmail para que OSIA pueda leer y buscar tus correos.",
    },
    "mcp.gmail_account": {
        "en": "Connected as {email}",
        "fr": "Connecté avec {email}",
        "zh": "已连接为 {email}",
        "ja": "{email} として接続済み",
        "de": "Verbunden als {email}",
        "es": "Conectado como {email}",
    },
    "mcp.gmail_cap_disconnected": {
        "en": "Read-only is the default. Drafts and mailbox actions can be enabled later.",
        "fr": "La lecture seule est le mode par defaut. Brouillons et actions boite mail peuvent etre actives plus tard.",
        "zh": "Read-only is the default. Drafts and mailbox actions can be enabled later.",
        "ja": "Read-only is the default. Drafts and mailbox actions can be enabled later.",
        "de": "Nur-Lesezugriff ist Standard. Entwuerfe und Mailbox-Aktionen koennen spaeter aktiviert werden.",
        "es": "Solo lectura es el valor predeterminado. Borradores y acciones de buzon pueden activarse despues.",
    },
    "mcp.gmail_cap_readonly": {
        "en": "Read-only is connected. Elevate permissions to enable drafts, sending, labels, and read-state changes.",
        "fr": "La lecture seule est connectee. Elevez les permissions pour les brouillons, l'envoi, les libelles et lu/non lu.",
        "zh": "Read-only is connected. Elevate permissions to enable drafts, sending, labels, and read-state changes.",
        "ja": "Read-only is connected. Elevate permissions to enable drafts, sending, labels, and read-state changes.",
        "de": "Nur-Lesezugriff ist verbunden. Erweitern Sie fuer Entwuerfe, Senden, Labels und Lesestatus.",
        "es": "Solo lectura esta conectado. Eleva permisos para borradores, envio, etiquetas y estado de lectura.",
    },
    "mcp.gmail_cap_compose": {
        "en": "Draft creation and draft sending are enabled. Mailbox actions need gmail.modify.",
        "fr": "Creation et envoi de brouillons sont actifs. Les actions boite mail demandent gmail.modify.",
        "zh": "Draft creation and draft sending are enabled. Mailbox actions need gmail.modify.",
        "ja": "Draft creation and draft sending are enabled. Mailbox actions need gmail.modify.",
        "de": "Entwuerfe und Senden sind aktiviert. Mailbox-Aktionen brauchen gmail.modify.",
        "es": "Crear y enviar borradores esta activado. Las acciones de buzon requieren gmail.modify.",
    },
    "mcp.gmail_cap_modify": {
        "en": "Drafts, sending drafts, read/unread, and user-label changes are enabled.",
        "fr": "Brouillons, envoi, lu/non lu et libelles utilisateur sont actifs.",
        "zh": "Drafts, sending drafts, read/unread, and user-label changes are enabled.",
        "ja": "Drafts, sending drafts, read/unread, and user-label changes are enabled.",
        "de": "Entwuerfe, Senden, Gelesen/Ungelesen und Nutzerlabels sind aktiv.",
        "es": "Borradores, envio, leido/no leido y etiquetas de usuario estan activados.",
    },
    "mcp.gmail_failed": {
        "en": "Gmail needs attention: {error}",
        "fr": "Gmail requiert votre attention : {error}",
        "zh": "Gmail 需要处理：{error}",
        "ja": "Gmail の確認が必要です: {error}",
        "de": "Gmail benötigt Aufmerksamkeit: {error}",
        "es": "Gmail necesita atención: {error}",
    },
    "mcp.gmail_client_required": {
        "en": "A Google Web application OAuth client ID is required.",
        "fr": "Un ID client OAuth Google d'application Web est requis.",
        "zh": "需要 Google Web 应用 OAuth 客户端 ID。",
        "ja": "Google Web アプリ OAuth クライアント ID が必要です。",
        "de": "Eine Google OAuth-Client-ID vom Typ Webanwendung ist erforderlich.",
        "es": "Se requiere un ID de cliente OAuth de Google para aplicación web.",
    },
    "mcp.gmail_oauth_failed": {
        "en": "Gmail OAuth failed. Check the local Google Web application OAuth client and try again.",
        "fr": "L'OAuth Gmail a échoué. Vérifiez le client OAuth Google d'application Web local et réessayez.",
        "zh": "Gmail OAuth 失败。请检查本地 Google Web 应用 OAuth 客户端后重试。",
        "ja": "Gmail OAuth に失敗しました。ローカルの Google Web アプリ OAuth クライアントを確認して再試行してください。",
        "de": "Gmail OAuth ist fehlgeschlagen. Prüfen Sie den lokalen Google OAuth-Client vom Typ Webanwendung und versuchen Sie es erneut.",
        "es": "Falló OAuth de Gmail. Revisa el cliente OAuth local de Google para aplicación web e inténtalo de nuevo.",
    },
    "mcp.gmail_upgrade_failed": {
        "en": "Gmail permission upgrade failed. Add the optional Gmail scopes in Google Auth Platform, then try again.",
        "fr": "L'amelioration des permissions Gmail a echoue. Ajoutez les scopes Gmail optionnels dans Google Auth Platform, puis reessayez.",
        "zh": "Gmail permission upgrade failed. Add the optional Gmail scopes in Google Auth Platform, then try again.",
        "ja": "Gmail permission upgrade failed. Add the optional Gmail scopes in Google Auth Platform, then try again.",
        "de": "Gmail-Berechtigungserweiterung fehlgeschlagen. Fuegen Sie die optionalen Gmail-Bereiche in Google Auth Platform hinzu.",
        "es": "Fallo la ampliacion de permisos de Gmail. Anade los permisos opcionales de Gmail en Google Auth Platform y vuelve a intentarlo.",
    },
    "mcp.gmail_disconnect_failed": {
        "en": "Gmail disconnect failed. Try again.",
        "fr": "La déconnexion de Gmail a échoué. Réessayez.",
        "zh": "Gmail 断开连接失败。请重试。",
        "ja": "Gmail の切断に失敗しました。もう一度お試しください。",
        "de": "Gmail konnte nicht getrennt werden. Versuchen Sie es erneut.",
        "es": "No se pudo desconectar Gmail. Inténtalo de nuevo.",
    },
    "mcp.tooltip_google_bug": {
        "en": "Temporarily unavailable due to a bug on Google's side (the Gmail/Drive MCP server is in preview), not an OSIA problem. The connection will work as soon as Google fixes its service.",
        "fr": "Indisponible temporairement à cause d'un bug côté Google (serveur MCP Gmail/Drive en preview), pas un problème d'OSIA. La connexion fonctionnera dès que Google corrige son service.",
        "zh": "由于 Google 端的故障（Gmail/Drive 的 MCP 服务器处于预览阶段）暂时不可用，这不是 OSIA 的问题。一旦 Google 修复其服务，连接即可正常使用。",
        "ja": "Google 側の不具合（Gmail/Drive の MCP サーバーはプレビュー版）により一時的に利用できません。OSIA の問題ではありません。Google がサービスを修正すればすぐに接続できるようになります。",
        "de": "Vorübergehend nicht verfügbar wegen eines Fehlers auf Google-Seite (der Gmail/Drive-MCP-Server befindet sich in der Vorschau), kein OSIA-Problem. Die Verbindung funktioniert, sobald Google seinen Dienst behebt.",
        "es": "No disponible temporalmente debido a un error del lado de Google (el servidor MCP de Gmail/Drive está en versión preliminar), no es un problema de OSIA. La conexión funcionará en cuanto Google corrija su servicio.",
    },
    "mcp.status_disconnected": {
        "en": "Disconnected", "fr": "Déconnecté", "zh": "未连接",
        "ja": "未接続", "de": "Getrennt", "es": "Desconectado",
    },
    "mcp.status_connecting": {
        "en": "Connecting…", "fr": "Connexion…", "zh": "连接中…",
        "ja": "接続中…", "de": "Verbinde…", "es": "Conectando…",
    },
    "mcp.status_connected": {
        "en": "Connected", "fr": "Connecté", "zh": "已连接",
        "ja": "接続済み", "de": "Verbunden", "es": "Conectado",
    },
    "mcp.status_failed": {
        "en": "Failed", "fr": "Échec", "zh": "失败",
        "ja": "失敗", "de": "Fehlgeschlagen", "es": "Error",
    },
    "mcp.oauth_soon": {
        "en": "OAuth — soon", "fr": "OAuth — bientôt", "zh": "OAuth — 即将推出",
        "ja": "OAuth — 近日対応", "de": "OAuth — bald", "es": "OAuth — pronto",
    },
    "mcp.transport_soon": {
        "en": "HTTP — soon", "fr": "HTTP — bientôt", "zh": "HTTP — 即将推出",
        "ja": "HTTP — 近日対応", "de": "HTTP — bald", "es": "HTTP — pronto",
    },
    "deletion.confirm.cancel": {"en": "Cancel", "fr": "Annuler"},
    "deletion.confirm.allow": {
        "en": "Allow deletion", "fr": "Autoriser la suppression",
    },
    "mcp.field_slack_team": {
        "en": "Slack team ID", "fr": "ID d'équipe Slack", "zh": "Slack 团队 ID",
        "ja": "Slack チーム ID", "de": "Slack-Team-ID", "es": "ID de equipo de Slack",
    },
    "mcp.field_slack_team_ph": {
        "en": "e.g. T01234567", "fr": "ex. T01234567", "zh": "例如：T01234567",
        "ja": "例：T01234567", "de": "z. B. T01234567", "es": "p. ej. T01234567",
    },
    "mcp.add_custom": {
        "en": "Add custom server", "fr": "Ajouter un serveur",
        "zh": "添加自定义服务器", "ja": "カスタムサーバーを追加",
        "de": "Eigenen Server hinzufügen", "es": "Añadir servidor personalizado",
    },
    "mcp.remove": {
        "en": "Remove", "fr": "Supprimer", "zh": "移除",
        "ja": "削除", "de": "Entfernen", "es": "Quitar",
    },
    "mcp.lbl_token": {
        "en": "API token / key", "fr": "Jeton / clé d'API",
        "zh": "API 令牌 / 密钥", "ja": "API トークン / キー",
        "de": "API-Token / -Schlüssel", "es": "Token / clave de API",
    },
    "mcp.ph_token": {
        "en": "Paste token (stored locally, never synced)…",
        "fr": "Collez le jeton (stocké en local, jamais synchronisé)…",
        "zh": "粘贴令牌（本地存储，不会同步）…",
        "ja": "トークンを貼り付け（ローカル保存、同期されません）…",
        "de": "Token einfügen (lokal gespeichert, nie synchronisiert)…",
        "es": "Pega el token (se guarda localmente, nunca se sincroniza)…",
    },
    "mcp.lbl_client_id": {
        "en": "Google OAuth client ID", "fr": "ID client OAuth Google",
        "zh": "Google OAuth 客户端 ID", "ja": "Google OAuth クライアント ID",
        "de": "Google-OAuth-Client-ID", "es": "ID de cliente OAuth de Google",
    },
    "mcp.ph_client_id": {
        "en": "Paste your Google \"Desktop app\" client ID (stored locally)…",
        "fr": "Collez l'ID client Google « application de bureau » (stocké en local)…",
        "zh": "粘贴你的 Google“桌面应用”客户端 ID（本地存储）…",
        "ja": "Google「デスクトップ アプリ」クライアント ID を貼り付け（ローカル保存）…",
        "de": "Google-„Desktop-App“-Client-ID einfügen (lokal gespeichert)…",
        "es": "Pega el ID de cliente de la \"app de escritorio\" de Google (local)…",
    },
    "mcp.gmail_ph_client_id": {
        "en": "Paste your Google Web application client ID (stored locally)…",
        "fr": "Collez l'ID client Google d'application Web (stocké en local)…",
        "zh": "粘贴你的 Google Web 应用客户端 ID（本地存储）…",
        "ja": "Google Web アプリのクライアント ID を貼り付け（ローカル保存）…",
        "de": "Google-Webanwendungs-Client-ID einfügen (lokal gespeichert)…",
        "es": "Pega el ID de cliente de aplicación web de Google (local)…",
    },
    "mcp.lbl_client_secret": {
        "en": "Google OAuth client secret", "fr": "Secret client OAuth Google",
        "zh": "Google OAuth 客户端密钥", "ja": "Google OAuth クライアント シークレット",
        "de": "Google-OAuth-Client-Secret", "es": "Secreto de cliente OAuth de Google",
    },
    "mcp.ph_client_secret": {
        "en": "Paste your Google \"Desktop app\" client secret (stored locally)…",
        "fr": "Collez le secret client Google « application de bureau » (stocké en local)…",
        "zh": "粘贴你的 Google“桌面应用”客户端密钥（本地存储）…",
        "ja": "Google「デスクトップ アプリ」クライアント シークレットを貼り付け（ローカル保存）…",
        "de": "Google-„Desktop-App“-Client-Secret einfügen (lokal gespeichert)…",
        "es": "Pega el secreto de cliente de la \"app de escritorio\" de Google (local)…",
    },
    "mcp.gmail_ph_client_secret": {
        "en": "Paste your Google Web application client secret (stored locally)…",
        "fr": "Collez le secret client Google d'application Web (stocké en local)…",
        "zh": "粘贴你的 Google Web 应用客户端密钥（本地存储）…",
        "ja": "Google Web アプリのクライアント シークレットを貼り付け（ローカル保存）…",
        "de": "Google-Webanwendungs-Client-Secret einfügen (lokal gespeichert)…",
        "es": "Pega el secreto de aplicación web de Google (local)…",
    },
    "mcp.ph_client_secret_replace": {
        "en": "Paste a new secret, or leave blank to keep the current one...",
        "fr": "Collez un nouveau secret, ou laissez vide pour garder l'actuel...",
        "zh": "Paste a new secret, or leave blank to keep the current one...",
        "ja": "Paste a new secret, or leave blank to keep the current one...",
        "de": "Neues Secret einfuegen oder leer lassen, um das aktuelle zu behalten...",
        "es": "Pega un secreto nuevo o deja vacio para conservar el actual...",
    },
    "mcp.gmail_credentials_configured": {
        "en": "Google OAuth credentials are configured locally.",
        "fr": "Les identifiants OAuth Google sont configures localement.",
        "zh": "Google OAuth credentials are configured locally.",
        "ja": "Google OAuth credentials are configured locally.",
        "de": "Google-OAuth-Zugangsdaten sind lokal konfiguriert.",
        "es": "Las credenciales OAuth de Google estan configuradas localmente.",
    },
    "mcp.gmail_edit_credentials": {
        "en": "Edit credentials",
        "fr": "Modifier les identifiants",
        "zh": "Edit credentials",
        "ja": "Edit credentials",
        "de": "Zugangsdaten bearbeiten",
        "es": "Editar credenciales",
    },
    "mcp.lbl_client_id_slack": {
        "en": "Slack OAuth client ID", "fr": "ID client OAuth Slack",
        "zh": "Slack OAuth 客户端 ID", "ja": "Slack OAuth クライアント ID",
        "de": "Slack-OAuth-Client-ID", "es": "ID de cliente OAuth de Slack",
    },
    "mcp.ph_client_id_slack": {
        "en": "Paste your Slack app client ID (stored locally)…",
        "fr": "Collez l'ID client de votre app Slack (stocké en local)…",
        "zh": "粘贴你的 Slack 应用客户端 ID（本地存储）…",
        "ja": "Slack アプリのクライアント ID を貼り付け（ローカル保存）…",
        "de": "Client-ID Ihrer Slack-App einfügen (lokal gespeichert)…",
        "es": "Pega el ID de cliente de tu app de Slack (local)…",
    },
    "mcp.lbl_client_secret_slack": {
        "en": "Slack OAuth client secret", "fr": "Secret client OAuth Slack",
        "zh": "Slack OAuth 客户端密钥", "ja": "Slack OAuth クライアント シークレット",
        "de": "Slack-OAuth-Client-Secret", "es": "Secreto de cliente OAuth de Slack",
    },
    "mcp.ph_client_secret_slack": {
        "en": "Paste your Slack app client secret (stored locally)…",
        "fr": "Collez le secret client de votre app Slack (stocké en local)…",
        "zh": "粘贴你的 Slack 应用客户端密钥（本地存储）…",
        "ja": "Slack アプリのクライアント シークレットを貼り付け（ローカル保存）…",
        "de": "Client-Secret Ihrer Slack-App einfügen (lokal gespeichert)…",
        "es": "Pega el secreto de cliente de tu app de Slack (local)…",
    },
    # ── WOR-100 Phase 2: guided OAuth setup wizard (Gmail/Drive, model B) ──────
    # The card button + the 5-step _MCPOAuthWizardDialog (osia.gui.mcp_oauth_wizard).
    # URLs live in the wizard module (code), NEVER here — links are not translated.
    # ``{api}`` (step 2) and ``{scopes}`` (step 3) are filled per connector in code.
    "mcp.setup_guide": {
        "en": "How to get these →", "fr": "Comment les obtenir →",
        "zh": "如何获取这些 →", "ja": "取得方法 →",
        "de": "So erhalten Sie diese →", "es": "Cómo obtenerlos →",
    },
    "mcp.wizard.title": {
        "en": "Set up Google access", "fr": "Configurer l'accès Google",
        "zh": "设置 Google 访问", "ja": "Google アクセスの設定",
        "de": "Google-Zugriff einrichten", "es": "Configurar el acceso de Google",
    },
    "mcp.wizard.intro": {
        "en": "Create your own Google OAuth client so OSIA can connect to your account. About 15–30 minutes, one time.",
        "fr": "Créez votre propre client OAuth Google pour qu'OSIA puisse se connecter à votre compte. Environ 15–30 minutes, une seule fois.",
        "zh": "创建你自己的 Google OAuth 客户端，让 OSIA 能连接到你的账户。约 15–30 分钟，仅需一次。",
        "ja": "OSIA があなたのアカウントに接続できるよう、独自の Google OAuth クライアントを作成します。所要時間は約 15〜30 分、一度だけです。",
        "de": "Erstellen Sie Ihren eigenen Google-OAuth-Client, damit OSIA sich mit Ihrem Konto verbinden kann. Etwa 15–30 Minuten, einmalig.",
        "es": "Crea tu propio cliente OAuth de Google para que OSIA pueda conectarse a tu cuenta. Unos 15–30 minutos, una sola vez.",
    },
    "mcp.wizard.step_indicator": {
        "en": "Step {n} of {total}", "fr": "Étape {n} sur {total}",
        "zh": "第 {n} 步，共 {total} 步", "ja": "ステップ {n} / {total}",
        "de": "Schritt {n} von {total}", "es": "Paso {n} de {total}",
    },
    "mcp.wizard.step1_title": {
        "en": "1. Create a Google Cloud project",
        "fr": "1. Créez un projet Google Cloud",
        "zh": "1. 创建 Google Cloud 项目",
        "ja": "1. Google Cloud プロジェクトを作成",
        "de": "1. Google-Cloud-Projekt erstellen",
        "es": "1. Crea un proyecto de Google Cloud",
    },
    "mcp.wizard.step1_body": {
        "en": "Sign in with the Google account OSIA should use. Click \"New Project\", give it a name (e.g. \"OSIA\") and create it. Wait about 30 seconds, then make sure it is the project selected in the picker at the top of the page.",
        "fr": "Connectez-vous avec le compte Google qu'OSIA doit utiliser. Cliquez sur « Nouveau projet », donnez-lui un nom (ex. « OSIA ») et créez-le. Attendez environ 30 secondes, puis vérifiez qu'il s'agit bien du projet sélectionné dans le sélecteur en haut de la page.",
        "zh": "使用 OSIA 要使用的 Google 账户登录。点击“新建项目”，为其命名（例如“OSIA”）并创建。等待约 30 秒，然后确认它就是页面顶部选择器中选中的项目。",
        "ja": "OSIA で使用する Google アカウントでサインインします。「新しいプロジェクト」をクリックし、名前（例：「OSIA」）を付けて作成します。約 30 秒待ってから、ページ上部のセレクターで選択されているプロジェクトがそれであることを確認してください。",
        "de": "Melden Sie sich mit dem Google-Konto an, das OSIA verwenden soll. Klicken Sie auf „Neues Projekt“, geben Sie ihm einen Namen (z. B. „OSIA“) und erstellen Sie es. Warten Sie etwa 30 Sekunden und stellen Sie dann sicher, dass es das oben auf der Seite ausgewählte Projekt ist.",
        "es": "Inicia sesión con la cuenta de Google que OSIA debe usar. Haz clic en \"Nuevo proyecto\", ponle un nombre (p. ej. \"OSIA\") y créalo. Espera unos 30 segundos y asegúrate de que sea el proyecto seleccionado en el selector de la parte superior de la página.",
    },
    "mcp.wizard.step2_title": {
        "en": "2. Enable the MCP API", "fr": "2. Activez l'API MCP",
        "zh": "2. 启用 MCP API", "ja": "2. MCP API を有効化",
        "de": "2. MCP-API aktivieren", "es": "2. Activa la API de MCP",
    },
    "mcp.wizard.step2_body": {
        "en": "OSIA uses Google's MCP API ({api}) — NOT the classic \"Gmail API\" or \"Google Drive API\". Open the page below, confirm the right project is selected, then click \"Enable\". ⚠ Do not enable the classic Gmail/Drive API by mistake — it will not work.",
        "fr": "OSIA utilise l'API MCP de Google ({api}) — PAS l'API « Gmail » ni « Google Drive » classique. Ouvrez la page ci-dessous, confirmez que le bon projet est sélectionné, puis cliquez sur « Activer ». ⚠ N'activez pas l'API Gmail/Drive classique par erreur — elle ne fonctionnera pas.",
        "zh": "OSIA 使用 Google 的 MCP API（{api}）——而不是传统的“Gmail API”或“Google Drive API”。打开下方页面，确认已选择正确的项目，然后点击“启用”。⚠ 不要误启用传统的 Gmail/Drive API——它无法使用。",
        "ja": "OSIA は Google の MCP API（{api}）を使用します。従来の「Gmail API」や「Google Drive API」ではありません。下のページを開き、正しいプロジェクトが選択されていることを確認して「有効にする」をクリックします。⚠ 誤って従来の Gmail/Drive API を有効にしないでください。動作しません。",
        "de": "OSIA verwendet die MCP-API von Google ({api}) — NICHT die klassische „Gmail-API“ oder „Google-Drive-API“. Öffnen Sie die Seite unten, bestätigen Sie, dass das richtige Projekt ausgewählt ist, und klicken Sie auf „Aktivieren“. ⚠ Aktivieren Sie nicht versehentlich die klassische Gmail/Drive-API — sie funktioniert nicht.",
        "es": "OSIA usa la API de MCP de Google ({api}), NO la \"API de Gmail\" ni la \"API de Google Drive\" clásicas. Abre la página de abajo, confirma que esté seleccionado el proyecto correcto y haz clic en \"Habilitar\". ⚠ No habilites por error la API clásica de Gmail/Drive — no funcionará.",
    },
    "mcp.wizard.gmail_rest.step2_title": {
        "en": "2. Enable the Gmail API",
        "fr": "2. Activez l'API Gmail",
        "zh": "2. 启用 Gmail API",
        "ja": "2. Gmail API を有効化",
        "de": "2. Gmail API aktivieren",
        "es": "2. Habilita la API de Gmail",
    },
    "mcp.wizard.gmail_rest.step2_body": {
        "en": "OSIA's native Gmail REST integration uses the Gmail API ({api}). Open the page below, confirm the right project is selected, then click \"Enable\".",
        "fr": "L'intégration Gmail REST native d'OSIA utilise l'API Gmail ({api}). Ouvrez la page ci-dessous, confirmez que le bon projet est sélectionné, puis cliquez sur « Activer ».",
        "zh": "OSIA 的原生 Gmail REST 集成使用 Gmail API（{api}）。打开下方页面，确认已选择正确的项目，然后点击“启用”。",
        "ja": "OSIA のネイティブ Gmail REST 連携は Gmail API（{api}）を使用します。下のページを開き、正しいプロジェクトが選択されていることを確認して「有効にする」をクリックします。",
        "de": "Die native Gmail-REST-Integration von OSIA verwendet die Gmail API ({api}). Öffnen Sie die Seite unten, bestätigen Sie, dass das richtige Projekt ausgewählt ist, und klicken Sie auf „Aktivieren“.",
        "es": "La integración nativa de Gmail REST de OSIA usa la API de Gmail ({api}). Abre la página de abajo, confirma que esté seleccionado el proyecto correcto y haz clic en \"Habilitar\".",
    },
    "mcp.wizard.step3_title": {
        "en": "3. Configure the consent screen",
        "fr": "3. Configurez l'écran de consentement",
        "zh": "3. 配置同意屏幕",
        "ja": "3. 同意画面を設定",
        "de": "3. Zustimmungsbildschirm konfigurieren",
        "es": "3. Configura la pantalla de consentimiento",
    },
    "mcp.wizard.step3_body": {
        "en": "Open the Google Auth Platform. (a) If prompted, choose User type = External and fill in the app name and your email. (b) Under \"Audience\", add your own Google email as a Test user (the app stays in \"Testing\" — that is fine, only you can sign in). (c) Under \"Data Access\", click \"Add or remove scopes\" and add: {scopes}. ⚠ The scopes must be declared here or consent will fail.",
        "fr": "Ouvrez la Google Auth Platform. (a) Si demandé, choisissez Type d'utilisateur = Externe et renseignez le nom de l'application et votre e-mail. (b) Dans « Audience », ajoutez votre propre e-mail Google comme utilisateur de test (l'application reste en « Test » — c'est normal, vous seul pouvez vous connecter). (c) Dans « Accès aux données », cliquez sur « Ajouter ou supprimer des champs d'application » et ajoutez : {scopes}. ⚠ Les champs d'application doivent être déclarés ici, sinon le consentement échoue.",
        "zh": "打开 Google Auth Platform。(a) 如有提示，选择“用户类型 = 外部”，并填写应用名称和你的电子邮件。(b) 在“目标对象”中，将你自己的 Google 邮箱添加为测试用户（应用保持“测试”状态——这没问题，只有你能登录）。(c) 在“数据访问”中，点击“添加或移除范围”并添加：{scopes}。⚠ 必须在此声明这些范围，否则授权会失败。",
        "ja": "Google Auth Platform を開きます。(a) 求められたら、ユーザーの種類＝「外部」を選び、アプリ名とあなたのメールアドレスを入力します。(b)「対象ユーザー」で、自分の Google メールアドレスをテストユーザーとして追加します（アプリは「テスト」のままで構いません。サインインできるのはあなただけです）。(c)「データアクセス」で「スコープを追加または削除」をクリックし、次を追加します：{scopes}。⚠ スコープはここで宣言しないと同意が失敗します。",
        "de": "Öffnen Sie die Google Auth Platform. (a) Wählen Sie bei Aufforderung Nutzertyp = Extern und geben Sie den App-Namen und Ihre E-Mail-Adresse ein. (b) Fügen Sie unter „Zielgruppe“ Ihre eigene Google-E-Mail als Testnutzer hinzu (die App bleibt im Status „Testing“ — das ist in Ordnung, nur Sie können sich anmelden). (c) Klicken Sie unter „Datenzugriff“ auf „Bereiche hinzufügen oder entfernen“ und fügen Sie hinzu: {scopes}. ⚠ Die Bereiche müssen hier deklariert werden, sonst schlägt die Zustimmung fehl.",
        "es": "Abre la Google Auth Platform. (a) Si se solicita, elige Tipo de usuario = Externo y completa el nombre de la app y tu correo. (b) En \"Público\", añade tu propio correo de Google como usuario de prueba (la app permanece en \"Prueba\" — está bien, solo tú puedes iniciar sesión). (c) En \"Acceso a datos\", haz clic en \"Agregar o quitar permisos\" y añade: {scopes}. ⚠ Los permisos deben declararse aquí o el consentimiento fallará.",
    },
    "mcp.wizard.gmail_rest.step3_title": {
        "en": "3. Configure Google Auth Platform",
        "fr": "3. Configurez Google Auth Platform",
        "zh": "3. 配置 Google Auth Platform",
        "ja": "3. Google Auth Platform を設定",
        "de": "3. Google Auth Platform konfigurieren",
        "es": "3. Configura Google Auth Platform",
    },
    "mcp.wizard.gmail_rest.step3_body": {
        "en": "Open Google Auth Platform. (a) For personal Gmail accounts, choose User type = External if prompted, then fill in the app name and your email. (b) Under \"Audience\", add your own Gmail address as a Test user; add any other Gmail account you want to test. Testing mode is fine for personal/local open-source use. (c) Under \"Data Access\", add the scopes shown below. Gmail read-only stays the default; add gmail.compose only for drafts/sending, and gmail.modify only for read-state and label changes. Scopes: {scopes}. Gmail scopes are restricted/sensitive; public distribution beyond test users may require Google verification.",
        "fr": "Ouvrez Google Auth Platform. (a) Pour les comptes Gmail personnels, choisissez Type d'utilisateur = Externe si demandé, puis renseignez le nom de l'application et votre e-mail. (b) Dans « Audience », ajoutez votre propre adresse Gmail comme utilisateur de test ; ajoutez tout autre compte Gmail que vous voulez tester. Le mode Test convient à un usage personnel/local open-source. (c) Dans « Accès aux données », ajoutez ce champ d'application : {scopes}. Gmail en lecture seule est un champ Gmail restreint/sensible ; une distribution publique au-delà des utilisateurs de test peut exiger une vérification Google.",
        "zh": "打开 Google Auth Platform。(a) 对于个人 Gmail 账户，如有提示请选择“用户类型 = 外部”，然后填写应用名称和你的电子邮件。(b) 在“目标对象”中，将你自己的 Gmail 地址添加为测试用户；也添加你想测试的其他 Gmail 账户。测试模式适合个人/本地开源使用。(c) 在“数据访问”中添加此范围：{scopes}。Gmail 只读是受限/敏感的 Gmail 范围；如果向测试用户之外公开分发，可能需要 Google 验证。",
        "ja": "Google Auth Platform を開きます。(a) 個人の Gmail アカウントでは、求められたらユーザーの種類＝「外部」を選び、アプリ名とあなたのメールアドレスを入力します。(b)「対象ユーザー」で、自分の Gmail アドレスをテストユーザーとして追加し、テストしたい他の Gmail アカウントも追加します。個人/ローカルのオープンソース利用ならテストモードで問題ありません。(c)「データアクセス」でこのスコープを追加します：{scopes}。Gmail 読み取り専用は制限/機密 Gmail スコープです。テストユーザーを超えて公開配布する場合、Google の確認が必要になることがあります。",
        "de": "Öffnen Sie Google Auth Platform. (a) Wählen Sie für persönliche Gmail-Konten bei Aufforderung Nutzertyp = Extern und geben Sie dann den App-Namen und Ihre E-Mail-Adresse ein. (b) Fügen Sie unter „Zielgruppe“ Ihre eigene Gmail-Adresse als Testnutzer hinzu; fügen Sie jedes weitere Gmail-Konto hinzu, das Sie testen möchten. Der Testing-Modus ist für persönliche/lokale Open-Source-Nutzung in Ordnung. (c) Fügen Sie unter „Datenzugriff“ diesen Bereich hinzu: {scopes}. Gmail-Nur-Lesezugriff ist ein eingeschränkter/sensibler Gmail-Bereich; eine öffentliche Verteilung über Testnutzer hinaus kann eine Google-Verifizierung erfordern.",
        "es": "Abre Google Auth Platform. (a) Para cuentas personales de Gmail, elige Tipo de usuario = Externo si se solicita, y completa el nombre de la app y tu correo. (b) En \"Público\", añade tu propia dirección de Gmail como usuario de prueba; añade cualquier otra cuenta de Gmail que quieras probar. El modo de prueba está bien para uso personal/local de código abierto. (c) En \"Acceso a datos\", añade este permiso: {scopes}. Gmail de solo lectura es un permiso de Gmail restringido/sensible; la distribución pública más allá de usuarios de prueba puede requerir verificación de Google.",
    },
    "mcp.wizard.step4_title": {
        "en": "4. Create an OAuth client (Desktop app)",
        "fr": "4. Créez un client OAuth (application de bureau)",
        "zh": "4. 创建 OAuth 客户端（桌面应用）",
        "ja": "4. OAuth クライアントを作成（デスクトップ アプリ）",
        "de": "4. OAuth-Client erstellen (Desktop-App)",
        "es": "4. Crea un cliente OAuth (app de escritorio)",
    },
    "mcp.wizard.step4_body": {
        "en": "Click \"Create client\", then set Application type = Desktop app (⚠ NOT \"Web\" — OSIA uses a loopback redirect that only a Desktop-app client allows). Name it and create it. Copy the Client ID and Client secret from the dialog.",
        "fr": "Cliquez sur « Créer un client », puis définissez Type d'application = Application de bureau (⚠ PAS « Web » — OSIA utilise une redirection loopback que seul un client « application de bureau » autorise). Nommez-le et créez-le. Copiez l'ID client et le secret client depuis la boîte de dialogue.",
        "zh": "点击“创建客户端”，然后将应用类型设置为“桌面应用”（⚠ 不是“Web”——OSIA 使用仅桌面应用客户端才允许的回环重定向）。为其命名并创建。从对话框中复制客户端 ID 和客户端密钥。",
        "ja": "「クライアントを作成」をクリックし、アプリケーションの種類＝「デスクトップ アプリ」を選びます（⚠「ウェブ」ではありません。OSIA はデスクトップ アプリのクライアントのみが許可するループバック リダイレクトを使用します）。名前を付けて作成し、ダイアログから「クライアント ID」と「クライアント シークレット」をコピーします。",
        "de": "Klicken Sie auf „Client erstellen“ und setzen Sie dann Anwendungstyp = Desktop-App (⚠ NICHT „Web“ — OSIA verwendet eine Loopback-Weiterleitung, die nur ein Desktop-App-Client erlaubt). Benennen und erstellen Sie ihn. Kopieren Sie die Client-ID und den Client-Schlüssel aus dem Dialog.",
        "es": "Haz clic en \"Crear cliente\" y luego establece Tipo de aplicación = App de escritorio (⚠ NO \"Web\" — OSIA usa una redirección loopback que solo permite un cliente de app de escritorio). Ponle un nombre y créalo. Copia el ID de cliente y el secreto de cliente del cuadro de diálogo.",
    },
    "mcp.wizard.gmail_rest.step4_title": {
        "en": "4. Create an OAuth client (Web application)",
        "fr": "4. Créez un client OAuth (application Web)",
        "zh": "4. 创建 OAuth 客户端（Web 应用）",
        "ja": "4. OAuth クライアントを作成（ウェブ アプリ）",
        "de": "4. OAuth-Client erstellen (Webanwendung)",
        "es": "4. Crea un cliente OAuth (aplicación web)",
    },
    "mcp.wizard.gmail_rest.step4_body": {
        "en": "Click \"Create client\" and choose Web application. Register both exact authorized redirect URIs: http://127.0.0.1:8975/callback and {callback}. Then copy the Client ID and Client secret. The HTTPS callback is required for Mobile; a Desktop client supports PC-only loopback and cannot complete Mobile OAuth.",
        "fr": "Cliquez sur « Créer un client » et choisissez Application Web. Enregistrez exactement ces deux URI de redirection autorisés : http://127.0.0.1:8975/callback et {callback}. Copiez ensuite l'ID client et le secret client. Le callback HTTPS est requis pour Mobile ; un client Bureau ne prend en charge que le loopback PC.",
        "zh": "点击“创建客户端”并选择“Web 应用”。准确注册两个已获授权的重定向 URI：http://127.0.0.1:8975/callback 和 {callback}。然后复制客户端 ID 和客户端密钥。移动端需要 HTTPS 回调；桌面客户端只能完成电脑回环授权。",
        "ja": "「クライアントを作成」で「ウェブ アプリ」を選び、承認済みリダイレクト URI として http://127.0.0.1:8975/callback と {callback} を正確に登録します。クライアント ID とシークレットをコピーしてください。Mobile には HTTPS コールバックが必要です。",
        "de": "Klicken Sie auf „Client erstellen“ und wählen Sie Webanwendung. Registrieren Sie beide autorisierten Redirect-URIs exakt: http://127.0.0.1:8975/callback und {callback}. Kopieren Sie dann Client-ID und Client-Schlüssel. Der HTTPS-Callback ist für Mobile erforderlich.",
        "es": "Haz clic en \"Crear cliente\" y elige Aplicación web. Registra exactamente ambos URI de redirección autorizados: http://127.0.0.1:8975/callback y {callback}. Copia el ID y el secreto de cliente. Mobile necesita el callback HTTPS; un cliente de escritorio solo admite el loopback del PC.",
    },
    "mcp.wizard.step5_title": {
        "en": "5. Paste into OSIA and connect",
        "fr": "5. Collez dans OSIA et connectez",
        "zh": "5. 粘贴到 OSIA 并连接",
        "ja": "5. OSIA に貼り付けて接続",
        "de": "5. In OSIA einfügen und verbinden",
        "es": "5. Pega en OSIA y conecta",
    },
    "mcp.wizard.step5_body": {
        "en": "Back on this card, paste the Client ID and Client secret into the two fields, then click \"Connect with OAuth\". A browser opens for Google's consent screen — choose your account and approve. Note: while the \"temporarily unavailable\" badge is shown, this last step may still fail because of a bug on Google's side (the Gmail/Drive MCP server is in preview, issue #229) — your setup is correct and will work as soon as Google fixes its service.",
        "fr": "De retour sur cette carte, collez l'ID client et le secret client dans les deux champs, puis cliquez sur « Connecter via OAuth ». Un navigateur s'ouvre sur l'écran de consentement Google — choisissez votre compte et autorisez. Remarque : tant que le badge « temporairement indisponible » est affiché, cette dernière étape peut encore échouer à cause d'un bug côté Google (le serveur MCP Gmail/Drive est en preview, problème #229) — votre configuration est correcte et fonctionnera dès que Google corrigera son service.",
        "zh": "回到此卡片，将客户端 ID 和客户端密钥粘贴到两个字段中，然后点击“通过 OAuth 连接”。浏览器会打开 Google 的同意屏幕——选择你的账户并批准。注意：在显示“暂时不可用”徽章期间，最后这一步仍可能因 Google 端的故障而失败（Gmail/Drive 的 MCP 服务器处于预览阶段，问题 #229）——你的配置是正确的，一旦 Google 修复其服务即可使用。",
        "ja": "このカードに戻り、クライアント ID とクライアント シークレットを 2 つの欄に貼り付けて、「OAuth で接続」をクリックします。ブラウザーが開いて Google の同意画面が表示されるので、アカウントを選んで承認します。注意：「一時的に利用不可」バッジが表示されている間は、Google 側の不具合（Gmail/Drive の MCP サーバーはプレビュー版、問題 #229）により、この最後のステップが失敗することがあります。設定は正しく、Google がサービスを修正すればすぐに動作します。",
        "de": "Fügen Sie zurück auf dieser Karte die Client-ID und den Client-Schlüssel in die beiden Felder ein und klicken Sie dann auf „Mit OAuth verbinden“. Ein Browser öffnet den Google-Zustimmungsbildschirm — wählen Sie Ihr Konto und stimmen Sie zu. Hinweis: Solange das Abzeichen „vorübergehend nicht verfügbar“ angezeigt wird, kann dieser letzte Schritt wegen eines Fehlers auf Google-Seite noch fehlschlagen (der Gmail/Drive-MCP-Server befindet sich in der Vorschau, Problem #229) — Ihre Einrichtung ist korrekt und funktioniert, sobald Google seinen Dienst behebt.",
        "es": "De vuelta en esta tarjeta, pega el ID de cliente y el secreto de cliente en los dos campos y luego haz clic en \"Conectar con OAuth\". Se abre un navegador con la pantalla de consentimiento de Google — elige tu cuenta y aprueba. Nota: mientras se muestre la insignia \"no disponible temporalmente\", este último paso puede fallar por un error del lado de Google (el servidor MCP de Gmail/Drive está en versión preliminar, problema #229) — tu configuración es correcta y funcionará en cuanto Google corrija su servicio.",
    },
    "mcp.wizard.gmail_rest.step5_title": {
        "en": "5. Paste into OSIA and connect Gmail",
        "fr": "5. Collez dans OSIA et connectez Gmail",
        "zh": "5. 粘贴到 OSIA 并连接 Gmail",
        "ja": "5. OSIA に貼り付けて Gmail に接続",
        "de": "5. In OSIA einfügen und Gmail verbinden",
        "es": "5. Pega en OSIA y conecta Gmail",
    },
    "mcp.wizard.gmail_rest.step5_body": {
        "en": "Back on the Gmail card, paste the Client ID and Client secret into the fields, then click \"Connect Gmail\" for read-only access. Later, use \"Elevate OSIA permissions\" if you added gmail.compose and gmail.modify for drafts, sending, read-state, and label changes. OSIA stores the OAuth client and tokens only in local gitignored config files (oauth_tokens.json), never in settings.json.",
        "fr": "De retour sur la carte Gmail, collez l'ID client et le secret client dans les champs, puis cliquez sur « Connecter Gmail ». Un navigateur ouvre l'écran de consentement Google ; choisissez votre compte et autorisez. OSIA stocke le client OAuth et les jetons uniquement dans des fichiers de configuration locaux ignorés par Git (oauth_tokens.json), jamais dans settings.json.",
        "zh": "回到 Gmail 卡片，将客户端 ID 和客户端密钥粘贴到字段中，然后点击“连接 Gmail”。浏览器会打开 Google 的同意屏幕；选择你的账户并批准。OSIA 只会将 OAuth 客户端和令牌存储在本地被 Git 忽略的配置文件（oauth_tokens.json）中，绝不会写入 settings.json。",
        "ja": "Gmail カードに戻り、クライアント ID とクライアント シークレットを欄に貼り付けて、「Gmail に接続」をクリックします。ブラウザーで Google の同意画面が開くので、アカウントを選んで承認します。OSIA は OAuth クライアントとトークンをローカルの Git 無視設定ファイル（oauth_tokens.json）にのみ保存し、settings.json には保存しません。",
        "de": "Fügen Sie zurück auf der Gmail-Karte die Client-ID und den Client-Schlüssel in die Felder ein und klicken Sie dann auf „Gmail verbinden“. Ein Browser öffnet den Google-Zustimmungsbildschirm; wählen Sie Ihr Konto und stimmen Sie zu. OSIA speichert den OAuth-Client und die Tokens nur in lokalen, von Git ignorierten Konfigurationsdateien (oauth_tokens.json), niemals in settings.json.",
        "es": "De vuelta en la tarjeta de Gmail, pega el ID de cliente y el secreto de cliente en los campos y haz clic en \"Conectar Gmail\". Se abre un navegador con la pantalla de consentimiento de Google; elige tu cuenta y aprueba. OSIA guarda el cliente OAuth y los tokens solo en archivos de configuración locales ignorados por Git (oauth_tokens.json), nunca en settings.json.",
    },
    "mcp.wizard.open_link": {
        "en": "Open this page", "fr": "Ouvrir cette page",
        "zh": "打开此页面", "ja": "このページを開く",
        "de": "Diese Seite öffnen", "es": "Abrir esta página",
    },
    "mcp.wizard.prev": {
        "en": "Back", "fr": "Précédent", "zh": "上一步",
        "ja": "戻る", "de": "Zurück", "es": "Atrás",
    },
    "mcp.wizard.next": {
        "en": "Next", "fr": "Suivant", "zh": "下一步",
        "ja": "次へ", "de": "Weiter", "es": "Siguiente",
    },
    "mcp.wizard.done": {
        "en": "Done", "fr": "Terminé", "zh": "完成",
        "ja": "完了", "de": "Fertig", "es": "Listo",
    },
    "mcp.wizard.close": {
        "en": "Close", "fr": "Fermer", "zh": "关闭",
        "ja": "閉じる", "de": "Schließen", "es": "Cerrar",
    },
    "mcp.lbl_dir": {
        "en": "Allowed directory", "fr": "Dossier autorisé",
        "zh": "允许的目录", "ja": "許可するディレクトリ",
        "de": "Erlaubtes Verzeichnis", "es": "Carpeta permitida",
    },
    "mcp.ph_dir": {
        "en": "Folder OSIA may read/write…",
        "fr": "Dossier qu'OSIA peut lire/écrire…",
        "zh": "OSIA 可读写的文件夹…",
        "ja": "OSIA が読み書きできるフォルダー…",
        "de": "Ordner, den OSIA lesen/schreiben darf…",
        "es": "Carpeta que OSIA puede leer/escribir…",
    },
    "mcp.authentication": {
        "en": "Authentication",
        "fr": "Authentification",
        "de": "Authentifizierung",
        "es": "Autenticación",
        "ja": "認証",
        "zh": "身份验证",
    },
    "mcp.auth_none": {
        "en": "No authentication",
        "fr": "Sans authentification",
        "de": "Ohne Authentifizierung",
        "es": "Sin autenticación",
        "ja": "認証なし",
        "zh": "无需身份验证",
    },
    "mcp.field_token": {
        "en": "Access token",
        "fr": "Jeton d’accès",
        "de": "Zugriffstoken",
        "es": "Token de acceso",
        "ja": "アクセストークン",
        "zh": "访问令牌",
    },
    "mcp.err_inline_secret": {"en": "Enter credentials in the token field. Configure its environment variable for stdio.", "fr": "Saisissez le secret dans le champ du jeton et indiquez la variable d’environnement pour stdio."},
    "mcp.err_command": {
        "en": "Enter the executable and its arguments.",
        "fr": "Saisissez l’exécutable et ses arguments.",
        "de": "Geben Sie den Befehl und seine Argumente ein.",
        "es": "Introduce el ejecutable y sus argumentos.",
        "ja": "実行ファイルと引数を入力してください。",
        "zh": "输入可执行文件及参数。",
    },
    "mcp.token_env_label": {"en": "Token environment variable", "fr": "Variable d’environnement du jeton", "de": "Token-Umgebungsvariable", "es": "Variable de entorno del token", "ja": "トークンの環境変数", "zh": "令牌环境变量"},
    "mcp.err_token_env": {
        "en": "Enter the environment variable the server reads for its token.",
        "fr": "Indiquez la variable d’environnement dans laquelle le serveur lit son jeton.",
        "de": "Geben Sie die Umgebungsvariable für das Token ein.",
        "es": "Introduce la variable de entorno del token.",
        "ja": "トークン用の環境変数を入力してください。",
        "zh": "输入服务器读取令牌的环境变量。",
    },
    "mcp.err_save": {
        "en": "The server could not be saved.",
        "fr": "L’enregistrement du serveur a échoué.",
        "de": "Der Server konnte nicht gespeichert werden.",
        "es": "No se pudo guardar el servidor.",
        "ja": "サーバーを保存できませんでした。",
        "zh": "无法保存服务器。",
    },
    "permissions.mobile_question": {
        "en": "Allow paired phones to connect to this PC on private or public networks using the local network and direct WebRTC? OSIA will remember your choice on this PC.",
        "fr": "Autoriser les téléphones associés à se connecter à ce PC sur les réseaux privés ou publics, par réseau local et WebRTC direct ? OSIA mémorisera votre choix sur ce PC.",
        "de": "Gekoppelten Telefonen die Verbindung zu diesem PC über das lokale Netzwerk und direktes WebRTC erlauben? OSIA merkt sich Ihre Auswahl.",
        "es": "¿Permitir la conexión de teléfonos vinculados a este PC por red local y WebRTC directo? OSIA recordará tu elección.",
        "ja": "ペアリングしたスマートフォンに、ローカルネットワークと WebRTC でこの PC への直接接続を許可しますか？ 選択は保存されます。",
        "zh": "允许已配对的手机通过局域网和 WebRTC 直连此电脑吗？OSIA 将记住您的选择。",
    },
    "permissions.save_failed": {"en": "Your choice could not be saved. Reopen Permissions to try again.", "fr": "Votre choix n’a pas pu être enregistré. Vous pouvez réessayer dans Autorisations."},
    "permissions.mobile_review": {
        "en": "Change mobile network access",
        "fr": "Modifier l’accès réseau du mobile",
        "de": "Mobilen Netzwerkzugriff ändern",
        "es": "Cambiar el acceso de red móvil",
        "ja": "モバイルのネットワークアクセスを変更",
        "zh": "更改移动网络访问权限",
    },
    "mcp.custom_title": {
        "en": "Add a custom MCP server", "fr": "Ajouter un serveur MCP personnalisé",
        "zh": "添加自定义 MCP 服务器", "ja": "カスタム MCP サーバーを追加",
        "de": "Eigenen MCP-Server hinzufügen", "es": "Añadir un servidor MCP personalizado",
    },
    "mcp.custom_hint": {
        "en": "Save the server, then choose Connect to use it.",
        "fr": "Enregistrez le serveur, puis cliquez sur Connecter pour l’utiliser.",
        "de": "Speichern Sie den Server und wählen Sie dann Verbinden.",
        "es": "Guarda el servidor y selecciona Conectar para usarlo.",
        "ja": "サーバーを保存してから「接続」を選びます。",
        "zh": "保存服务器后，选择“连接”即可使用。",
    },
    "mcp.field_name": {
        "en": "Name", "fr": "Nom", "zh": "名称",
        "ja": "名前", "de": "Name", "es": "Nombre",
    },
    "mcp.field_name_ph": {
        "en": "e.g. My server", "fr": "ex. Mon serveur", "zh": "例如：我的服务器",
        "ja": "例：マイサーバー", "de": "z. B. Mein Server", "es": "p. ej. Mi servidor",
    },
    "mcp.field_command": {
        "en": "Command (stdio)", "fr": "Commande (stdio)", "zh": "命令 (stdio)",
        "ja": "コマンド (stdio)", "de": "Befehl (stdio)", "es": "Comando (stdio)",
    },
    "mcp.field_command_ph": {
        "en": "e.g. npx -y @scope/server …",
        "fr": "ex. npx -y @scope/server …",
        "zh": "例如：npx -y @scope/server …",
        "ja": "例：npx -y @scope/server …",
        "de": "z. B. npx -y @scope/server …",
        "es": "p. ej. npx -y @scope/server …",
    },
    "mcp.field_url": {
        "en": "URL (remote)", "fr": "URL (distant)", "zh": "URL（远程）",
        "ja": "URL（リモート）", "de": "URL (remote)", "es": "URL (remoto)",
    },
    "mcp.field_url_ph": {
        "en": "https://…", "fr": "https://…", "zh": "https://…",
        "ja": "https://…", "de": "https://…", "es": "https://…",
    },
    "mcp.field_token_optional": {
        "en": "Token (optional)", "fr": "Jeton (facultatif)", "zh": "令牌（可选）",
        "ja": "トークン（任意）", "de": "Token (optional)", "es": "Token (opcional)",
    },
    "mcp.field_token_ph": {
        "en": "Stored locally, never synced…",
        "fr": "Stocké en local, jamais synchronisé…",
        "zh": "本地存储，不会同步…",
        "ja": "ローカル保存、同期されません…",
        "de": "Lokal gespeichert, nie synchronisiert…",
        "es": "Se guarda localmente, nunca se sincroniza…",
    },
    "mcp.field_token_env_optional": {
        "en": "Token env var (stdio, optional)",
        "fr": "Variable d'env. du jeton (stdio, facultatif)",
        "zh": "令牌环境变量 (stdio，可选)",
        "ja": "トークンの環境変数 (stdio、任意)",
        "de": "Token-Umgebungsvariable (stdio, optional)",
        "es": "Variable de entorno del token (stdio, opcional)",
    },
    "mcp.field_token_env_ph": {
        "en": "e.g. MY_API_KEY", "fr": "ex. MY_API_KEY", "zh": "例如：MY_API_KEY",
        "ja": "例：MY_API_KEY", "de": "z. B. MY_API_KEY", "es": "p. ej. MY_API_KEY",
    },
    "mcp.err_name": {
        "en": "Please enter a name.", "fr": "Veuillez saisir un nom.",
        "zh": "请输入名称。", "ja": "名前を入力してください。",
        "de": "Bitte einen Namen eingeben.", "es": "Introduce un nombre.",
    },
    "mcp.err_transport": {
        "en": "Provide exactly one of: a command or a URL.",
        "fr": "Indiquez exactement l'un des deux : une commande ou une URL.",
        "zh": "请仅提供其一：命令或 URL。",
        "ja": "コマンドか URL のいずれか一方だけを指定してください。",
        "de": "Geben Sie genau eines an: einen Befehl oder eine URL.",
        "es": "Indica exactamente uno: un comando o una URL.",
    },
    "mcp.err_url": {
        "en": "Enter an HTTPS URL without embedded credentials.",
        "fr": "Saisissez une adresse HTTPS sans identifiants intégrés.",
        "de": "Geben Sie eine HTTPS-Adresse ohne Zugangsdaten ein.",
        "es": "Introduce una URL HTTPS sin credenciales.",
        "ja": "認証情報を含まない HTTPS URL を入力してください。",
        "zh": "输入不含凭据的 HTTPS 地址。",
    },
    "mcp.desc.filesystem": {
        "en": "Read & write local files in an allowed folder.",
        "fr": "Lire et écrire des fichiers locaux dans un dossier autorisé.",
        "zh": "在允许的文件夹中读写本地文件。",
        "ja": "許可されたフォルダー内のローカルファイルを読み書きします。",
        "de": "Lokale Dateien in einem erlaubten Ordner lesen und schreiben.",
        "es": "Leer y escribir archivos locales en una carpeta permitida.",
    },
    "mcp.desc.brave": {
        "en": "Web & local search via the Brave Search API.",
        "fr": "Recherche web et locale via l'API Brave Search.",
        "zh": "通过 Brave Search API 进行网络与本地搜索。",
        "ja": "Brave Search API によるウェブ・ローカル検索。",
        "de": "Web- und lokale Suche über die Brave-Search-API.",
        "es": "Búsqueda web y local mediante la API de Brave Search.",
    },
    "mcp.desc.github": {
        "en": "Repos, issues & pull requests on GitHub.",
        "fr": "Dépôts, issues et pull requests sur GitHub.",
        "zh": "GitHub 上的仓库、议题与拉取请求。",
        "ja": "GitHub のリポジトリ・Issue・プルリクエスト。",
        "de": "Repos, Issues und Pull Requests auf GitHub.",
        "es": "Repos, incidencias y pull requests en GitHub.",
    },
    "mcp.desc.slack": {
        "en": "Read & post via Slack remote MCP. Requires a Slack OAuth app.",
        "fr": "Lire et publier via le MCP distant Slack. Nécessite une app OAuth Slack.",
        "zh": "通过 Slack 远程 MCP 读取和发布消息。需要 Slack OAuth 应用。",
        "ja": "Slack のリモート MCP でメッセージを読み書きします。Slack OAuth アプリが必要です。",
        "de": "Über Slacks Remote-MCP lesen und posten. Erfordert eine Slack-OAuth-App.",
        "es": "Lee y publica con el MCP remoto de Slack. Requiere una app OAuth de Slack.",
    },
    "mcp.desc.notion": {
        "en": "Pages & databases in your Notion workspace.",
        "fr": "Pages et bases de données de votre espace Notion.",
        "zh": "你的 Notion 工作区中的页面与数据库。",
        "ja": "Notion ワークスペースのページとデータベース。",
        "de": "Seiten und Datenbanken in Ihrem Notion-Workspace.",
        "es": "Páginas y bases de datos de tu espacio de Notion.",
    },
    "mcp.desc.linear": {
        "en": "Issues, projects & cycles in Linear.",
        "fr": "Issues, projets et cycles dans Linear.",
        "zh": "Linear 中的议题、项目与周期。",
        "ja": "Linear の Issue・プロジェクト・サイクル。",
        "de": "Issues, Projekte und Zyklen in Linear.",
        "es": "Incidencias, proyectos y ciclos en Linear.",
    },
    "mcp.desc.gdrive": {
        "en": "Browse & read files in Google Drive (beta).",
        "fr": "Parcourir et lire des fichiers dans Google Drive (bêta).",
        "zh": "浏览并读取 Google Drive 中的文件（测试版）。",
        "ja": "Google Drive のファイルを閲覧・読み取りします（ベータ）。",
        "de": "Dateien in Google Drive durchsuchen und lesen (Beta).",
        "es": "Explorar y leer archivos en Google Drive (beta).",
    },
    "mcp.desc.gmail": {
        "en": "Native Gmail REST integration · read-only email search and reading.",
        "fr": "Intégration native Gmail REST · recherche et lecture des e-mails en lecture seule.",
        "zh": "原生 Gmail REST 集成 · 只读搜索和读取邮件。",
        "ja": "ネイティブ Gmail REST 連携 · メール検索と読み取り専用アクセス。",
        "de": "Native Gmail-REST-Integration · E-Mail-Suche und Lesen mit Nur-Lese-Zugriff.",
        "es": "Integración nativa de Gmail REST · búsqueda y lectura de correo en solo lectura.",
    },
    "mcp.desc.gmail_legacy": {
        "en": "Legacy Google Gmail MCP fallback (temporarily unavailable).",
        "fr": "Secours MCP Google Gmail historique (temporairement indisponible).",
        "zh": "旧版 Google Gmail MCP 回退项（暂时不可用）。",
        "ja": "従来の Google Gmail MCP フォールバック（一時的に利用不可）。",
        "de": "Legacy-Fallback für Google Gmail MCP (vorübergehend nicht verfügbar).",
        "es": "Respaldo heredado de Google Gmail MCP (no disponible temporalmente).",
    },
    # WOR-94 — vendor-maintained remote MCP connectors.
    "mcp.desc.sentry": {
        "en": "Errors, issues & performance in Sentry.",
        "fr": "Erreurs, issues et performances dans Sentry.",
        "zh": "Sentry 中的错误、问题与性能。",
        "ja": "Sentry のエラー・Issue・パフォーマンス。",
        "de": "Fehler, Issues und Performance in Sentry.",
        "es": "Errores, incidencias y rendimiento en Sentry.",
    },
    "mcp.desc.stripe": {
        "en": "Payments, customers & invoices in Stripe.",
        "fr": "Paiements, clients et factures dans Stripe.",
        "zh": "Stripe 中的支付、客户与发票。",
        "ja": "Stripe の支払い・顧客・請求書。",
        "de": "Zahlungen, Kunden und Rechnungen in Stripe.",
        "es": "Pagos, clientes y facturas en Stripe.",
    },
    "mcp.desc.vercel": {
        "en": "Projects, deployments & logs on Vercel.",
        "fr": "Projets, déploiements et logs sur Vercel.",
        "zh": "Vercel 上的项目、部署与日志。",
        "ja": "Vercel のプロジェクト・デプロイ・ログ。",
        "de": "Projekte, Deployments und Logs auf Vercel.",
        "es": "Proyectos, despliegues y registros en Vercel.",
    },
    "mcp.desc.supabase": {
        "en": "Tables, queries & projects in Supabase.",
        "fr": "Tables, requêtes et projets dans Supabase.",
        "zh": "Supabase 中的数据表、查询与项目。",
        "ja": "Supabase のテーブル・クエリ・プロジェクト。",
        "de": "Tabellen, Abfragen und Projekte in Supabase.",
        "es": "Tablas, consultas y proyectos en Supabase.",
    },
    "mcp.desc.neon": {
        "en": "Postgres databases & branches on Neon.",
        "fr": "Bases Postgres et branches sur Neon.",
        "zh": "Neon 上的 Postgres 数据库与分支。",
        "ja": "Neon の Postgres データベースとブランチ。",
        "de": "Postgres-Datenbanken und Branches auf Neon.",
        "es": "Bases de datos Postgres y ramas en Neon.",
    },
    "mcp.desc.atlassian": {
        "en": "Jira issues & Confluence pages on Atlassian.",
        "fr": "Tickets Jira et pages Confluence sur Atlassian.",
        "zh": "Atlassian 的 Jira 议题与 Confluence 页面。",
        "ja": "Atlassian の Jira 課題と Confluence ページ。",
        "de": "Jira-Vorgänge und Confluence-Seiten bei Atlassian.",
        "es": "Incidencias de Jira y páginas de Confluence en Atlassian.",
    },
    "mcp.desc.canva": {
        "en": "Designs, assets & brand kits in Canva.",
        "fr": "Designs, ressources et kits de marque dans Canva.",
        "zh": "Canva 中的设计、素材与品牌套件。",
        "ja": "Canva のデザイン・素材・ブランドキット。",
        "de": "Designs, Assets und Brand-Kits in Canva.",
        "es": "Diseños, recursos y kits de marca en Canva.",
    },
    "mcp.desc.paypal": {
        "en": "Payments, invoices & transactions in PayPal.",
        "fr": "Paiements, factures et transactions dans PayPal.",
        "zh": "PayPal 中的付款、发票与交易。",
        "ja": "PayPal の支払い・請求書・取引。",
        "de": "Zahlungen, Rechnungen und Transaktionen in PayPal.",
        "es": "Pagos, facturas y transacciones en PayPal.",
    },
    "mcp.desc.asana": {
        "en": "Tasks, projects & teams in Asana.",
        "fr": "Tâches, projets et équipes dans Asana.",
        "zh": "Asana 中的任务、项目与团队。",
        "ja": "Asana のタスク・プロジェクト・チーム。",
        "de": "Aufgaben, Projekte und Teams in Asana.",
        "es": "Tareas, proyectos y equipos en Asana.",
    },
    "mcp.desc.hubspot": {
        "en": "CRM contacts, deals & companies in HubSpot.",
        "fr": "Contacts CRM, transactions et entreprises dans HubSpot.",
        "zh": "HubSpot 中的 CRM 联系人、交易与公司。",
        "ja": "HubSpot の CRM 連絡先・取引・会社。",
        "de": "CRM-Kontakte, Deals und Unternehmen in HubSpot.",
        "es": "Contactos CRM, negocios y empresas en HubSpot.",
    },
    "mcp.desc.figma": {
        "en": "Designs & files in Figma (beta).",
        "fr": "Designs et fichiers dans Figma (bêta).",
        "zh": "Figma 中的设计与文件（测试版）。",
        "ja": "Figma のデザインとファイル（ベータ）。",
        "de": "Designs und Dateien in Figma (Beta).",
        "es": "Diseños y archivos en Figma (beta).",
    },
    "settings.minimize": {
        "en": "Minimize",
        "fr": "Réduire",
        "zh": "最小化",
        "ja": "最小化",
        "de": "Minimieren",
        "es": "Minimizar",
    },
    # — Startup section (autostart services) —
    "settings.startup": {
        "en": "Startup",
        "fr": "Démarrage",
        "zh": "启动",
        "ja": "起動",
        "de": "Autostart",
        "es": "Inicio",
    },
    "settings.startup_sub": {
        "en": "Launch mobile connectivity at startup.",
        "fr": "Lancer la connectivité mobile au démarrage.",
        "zh": "启动时开启移动连接。",
        "ja": "起動時にモバイル接続を開始します。",
        "de": "Mobile Verbindung beim Start aktivieren.",
        "es": "Iniciar la conectividad móvil al arrancar.",
    },
    "settings.startup_desc": {
        "en": "Your paired phone connects over the local network or direct WebRTC. Mobile connectivity is on by default.",
        "fr": "Votre téléphone associé se connecte par le réseau local ou par WebRTC direct. La connectivité mobile est activée par défaut.",
        "de": "Ihr gekoppeltes Telefon verbindet sich über das lokale Netzwerk oder direkt per WebRTC. Die mobile Verbindung ist standardmäßig aktiviert.",
        "es": "Tu teléfono vinculado se conecta por red local o WebRTC directo. La conexión móvil está activada de forma predeterminada.",
        "ja": "ペアリングしたスマートフォンはローカルネットワークまたは WebRTC で直接接続します。モバイル接続は既定で有効です。",
        "zh": "已配对的手机通过局域网或 WebRTC 直连。移动连接默认开启。",
    },
    "settings.startup_mobile_server": {
        "en": "Mobile connectivity",
        "fr": "Connectivité mobile",
        "zh": "移动连接",
        "ja": "モバイル接続",
        "de": "Mobile Verbindung",
        "es": "Conectividad móvil",
    },
    "settings.startup_cloudflare": {
        "en": "Cloudflare tunnel",
        "fr": "Tunnel Cloudflare",
        "zh": "Cloudflare 隧道",
        "ja": "Cloudflare トンネル",
        "de": "Cloudflare-Tunnel",
        "es": "Túnel de Cloudflare",
    },
    # — Floating capsule + autostart (WOR-22) —
    "settings.capsule": {
        "en": "Floating capsule",
        "fr": "Capsule flottante",
        "zh": "浮动胶囊",
        "ja": "フローティングカプセル",
        "de": "Schwebende Kapsel",
        "es": "Cápsula flotante",
    },
    "settings.capsule_sub": {
        "en": "Show the capsule; launch at login.",
        "fr": "Afficher la capsule ; lancer au démarrage.",
        "zh": "显示胶囊；登录时启动。",
        "ja": "カプセルを表示、ログイン時に起動。",
        "de": "Kapsel anzeigen; beim Anmelden starten.",
        "es": "Mostrar la cápsula; lanzar al iniciar sesión.",
    },
    "settings.capsule_desc": {
        "en": "The floating capsule is the small always-on-top button you click to talk to OSIA. Turn it off to keep OSIA in the tray only, or enable launch-at-login to start OSIA automatically.",
        "fr": "La capsule flottante est le petit bouton toujours au premier plan sur lequel vous cliquez pour parler à OSIA. Désactivez-la pour garder OSIA uniquement dans la barre des tâches, ou activez le lancement au démarrage pour ouvrir OSIA automatiquement.",
        "zh": "浮动胶囊是始终置顶的小按钮，点击它即可与 OSIA 对话。关闭它可让 OSIA 仅驻留在系统托盘中，或启用登录时启动以自动打开 OSIA。",
        "ja": "フローティングカプセルは常に最前面に表示される小さなボタンで、クリックすると OSIA と話せます。オフにすると OSIA はトレイのみに常駐し、ログイン時に起動を有効にすると OSIA が自動的に開きます。",
        "de": "Die schwebende Kapsel ist die kleine, stets im Vordergrund liegende Schaltfläche, die Sie anklicken, um mit OSIA zu sprechen. Schalten Sie sie aus, um OSIA nur im Infobereich zu behalten, oder aktivieren Sie den Start bei der Anmeldung, damit OSIA automatisch öffnet.",
        "es": "La cápsula flotante es el pequeño botón siempre visible que pulsas para hablar con OSIA. Desactívala para mantener OSIA solo en la bandeja, o activa el lanzamiento al iniciar sesión para abrir OSIA automáticamente.",
    },
    "settings.show_capsule": {
        "en": "Show the floating capsule",
        "fr": "Afficher la capsule flottante",
        "zh": "显示浮动胶囊",
        "ja": "フローティングカプセルを表示",
        "de": "Schwebende Kapsel anzeigen",
        "es": "Mostrar la cápsula flotante",
    },
    "settings.osia_window_shortcut": {
        "en": "Press Ctrl + Alt + O to show or hide the OSIA window.",
        "fr": "Appuyez sur Ctrl + Alt + O pour afficher ou masquer la fenêtre OSIA.",
        "zh": "按 Ctrl + Alt + O 显示或隐藏 OSIA 窗口。",
        "ja": "Ctrl + Alt + O を押すと OSIA ウィンドウの表示と非表示を切り替えられます。",
        "de": "Drücken Sie Strg + Alt + O, um das OSIA-Fenster ein- oder auszublenden.",
        "es": "Pulsa Ctrl + Alt + O para mostrar u ocultar la ventana de OSIA.",
    },
    "settings.autostart_gui": {
        "en": "Launch OSIA at startup",
        "fr": "Lancer OSIA au démarrage",
        "zh": "开机时启动 OSIA",
        "ja": "起動時に OSIA を起動",
        "de": "OSIA beim Start ausführen",
        "es": "Iniciar OSIA al arrancar",
    },
    # — Controlled desktop relaunch (WOR-144) —
    "settings.restart": {
        "en": "Restart OSIA",
        "fr": "Relancer OSIA",
        "zh": "重启 OSIA",
        "ja": "OSIA を再起動",
        "de": "OSIA neu starten",
        "es": "Reiniciar OSIA",
    },
    "settings.restart_sub": {
        "en": "Close and reopen the desktop application.",
        "fr": "Fermer puis rouvrir l’application de bureau.",
        "zh": "关闭并重新打开桌面应用。",
        "ja": "デスクトップアプリを閉じて再度開きます。",
        "de": "Desktop-Anwendung schließen und erneut öffnen.",
        "es": "Cerrar y volver a abrir la aplicación de escritorio.",
    },
    "settings.restart_desc": {
        "en": "Your settings and background-server state are preserved.",
        "fr": "Vos réglages et l’état du serveur en arrière-plan sont conservés.",
        "zh": "您的设置和后台服务器状态将保留。",
        "ja": "設定とバックグラウンドサーバーの状態は保持されます。",
        "de": "Einstellungen und Status des Hintergrundservers bleiben erhalten.",
        "es": "Se conservan los ajustes y el estado del servidor en segundo plano.",
    },
    "settings.restart_button": {
        "en": "Restart OSIA",
        "fr": "Relancer OSIA",
        "zh": "重启 OSIA",
        "ja": "OSIA を再起動",
        "de": "OSIA neu starten",
        "es": "Reiniciar OSIA",
    },
    "settings.restart_confirm_title": {
        "en": "Restart OSIA?",
        "fr": "Relancer OSIA ?",
        "zh": "重启 OSIA？",
        "ja": "OSIA を再起動しますか？",
        "de": "OSIA neu starten?",
        "es": "¿Reiniciar OSIA?",
    },
    "settings.restart_confirm_text": {
        "en": "OSIA will close gracefully and reopen once.",
        "fr": "OSIA va se fermer proprement puis se rouvrir une seule fois.",
        "zh": "OSIA 将安全关闭并仅重新打开一次。",
        "ja": "OSIA は正常に終了し、1 度だけ再度開きます。",
        "de": "OSIA wird ordnungsgemäß beendet und einmal neu geöffnet.",
        "es": "OSIA se cerrará correctamente y volverá a abrirse una vez.",
    },
    "settings.restart_pending": {
        "en": "Restarting OSIA…",
        "fr": "Relance d’OSIA…",
        "zh": "正在重启 OSIA…",
        "ja": "OSIA を再起動中…",
        "de": "OSIA wird neu gestartet…",
        "es": "Reiniciando OSIA…",
    },
    "settings.restart_error": {
        "en": "Restart could not be prepared. Please try again.",
        "fr": "La relance n’a pas pu être préparée. Réessayez.",
        "zh": "无法准备重启。请重试。",
        "ja": "再起動を準備できませんでした。もう一度お試しください。",
        "de": "Der Neustart konnte nicht vorbereitet werden. Bitte erneut versuchen.",
        "es": "No se pudo preparar el reinicio. Inténtalo de nuevo.",
    },
    "settings.close_button": {"en": "Close OSIA", "fr": "Fermer OSIA"},
    "settings.close_confirm_title": {
        "en": "Close OSIA?",
        "fr": "Fermer OSIA ?",
    },
    "settings.close_confirm_text": {
        "en": "OSIA and its mobile connection will stop. Launch-at-login will stay configured.",
        "fr": "OSIA et sa connexion mobile vont s’arrêter. Le lancement au démarrage restera configuré.",
    },
    "settings.close_cancel": {"en": "Cancel", "fr": "Annuler"},
    "settings.close_pending": {"en": "Closing OSIA…", "fr": "Fermeture d’OSIA…"},
    "settings.close_error": {
        "en": "OSIA could not close its mobile connection. Please try again.",
        "fr": "OSIA n’a pas pu fermer sa connexion mobile. Réessayez.",
    },
    "settings.getting_started": {
        "en": "OSIA Guide",
        "fr": "Guide OSIA",
    },
    "settings.getting_started_sub": {
        "en": "Learn the basic settings in 14 illustrated steps.",
        "fr": "Découvre les réglages de base en 14 étapes illustrées.",
    },
    "settings.getting_started_desc": {
        "en": "Customize OSIA, connect a provider, select a model, and set up voice.",
        "fr": "Personnalise OSIA, connecte un fournisseur, choisis un modèle et règle la voix.",
    },
    "settings.getting_started_button": {
        "en": "Open the OSIA guide",
        "fr": "Ouvrir le guide OSIA",
    },
    "guide.window_title": {"en": "OSIA Guide", "fr": "Guide OSIA"},
    "guide.title": {"en": "Learn OSIA", "fr": "Découvrir OSIA"},
    "guide.subtitle": {
        "en": "A complete guide, available offline at any time",
        "fr": "Un guide complet, disponible hors ligne à tout moment",
    },
    "guide.contents": {"en": "Contents", "fr": "Sommaire"},
    "guide.home_title": {"en": "Your OSIA learning guide", "fr": "Votre guide d’apprentissage OSIA"},
    "guide.home_intro": {
        "en": "Choose a category, then select any lesson from the table of contents. Your position is saved automatically; this guide never changes application settings.",
        "fr": "Choisissez une catégorie, puis une leçon dans le sommaire. Votre position est enregistrée automatiquement ; ce guide ne modifie jamais les réglages de l’application.",
    },
    "guide.home_hint": {
        "en": "Use Start or Resume below, or choose a chapter directly. Ctrl+Home returns here; Alt+Left and Alt+Right move between lessons.",
        "fr": "Utilisez Commencer ou Reprendre ci-dessous, ou choisissez directement un chapitre. Ctrl+Début revient ici ; Alt+Gauche et Alt+Droite changent de leçon.",
    },
    "guide.category_hint": {
        "en": "Choose a lesson in the table of contents, or use Start / Resume below.",
        "fr": "Choisissez une leçon dans le sommaire ou utilisez Commencer / Reprendre ci-dessous.",
    },
    "guide.lesson_count": {"en": "{count} lessons", "fr": "{count} leçons"},
    "guide.category_progress": {
        "en": "{current} of {total} completed",
        "fr": "{current} sur {total} terminées",
    },
    "guide.lesson_progress": {
        "en": "Lesson {current} of {total}",
        "fr": "Leçon {current} sur {total}",
    },
    "guide.remember": {"en": "Remember", "fr": "À retenir"},
    "guide.image_unavailable": {
        "en": "Screenshot unavailable.",
        "fr": "Capture indisponible.",
    },
    "guide.previous": {"en": "Previous", "fr": "Précédent"},
    "guide.next": {"en": "Next", "fr": "Suivant"},
    "guide.skip": {"en": "Skip", "fr": "Passer"},
    "guide.finish": {"en": "Finish", "fr": "Terminer"},
    "guide.close": {"en": "Close", "fr": "Fermer"},
    "guide.start": {"en": "Start", "fr": "Commencer"},
    "guide.resume": {"en": "Resume", "fr": "Reprendre"},
    # — Bottom navigation (icon tooltips) —
    "nav.conversations": {
        "en": "Conversations",
        "fr": "Conversations",
        "zh": "对话",
        "ja": "会話",
        "de": "Unterhaltungen",
        "es": "Conversaciones",
    },
    "nav.models": {
        "en": "Model",
        "fr": "Modèle",
        "zh": "模型",
        "ja": "モデル",
        "de": "Modell",
        "es": "Modelo",
    },
    "nav.settings": {
        "en": "Settings",
        "fr": "Paramètres",
        "zh": "设置",
        "ja": "設定",
        "de": "Einstellungen",
        "es": "Ajustes",
    },
}


# ── Active language state ────────────────────────────────────────────────

_current_lang: str | None = None
_listeners: list[Callable[[], None]] = []


def _load_lang_from_settings() -> str:
    try:
        from osia.config import get_setting
        lang = get_setting("language", DEFAULT_LANG)
    except Exception:
        lang = DEFAULT_LANG
    return lang if lang in LANGUAGES else DEFAULT_LANG


def get_language() -> str:
    """Return the active language code, loading it from settings on first use."""
    global _current_lang
    if _current_lang is None:
        _current_lang = _load_lang_from_settings()
    return _current_lang


def set_language(lang: str, persist: bool = True) -> None:
    """Switch the active language. Persists to settings and notifies listeners
    so the UI can re-translate in place. Unknown codes are ignored."""
    global _current_lang
    if lang not in LANGUAGES:
        return
    _current_lang = lang
    if persist:
        try:
            from osia.config import set_setting
            set_setting("language", lang)
        except Exception:
            pass
    for cb in list(_listeners):
        try:
            cb()
        except Exception:
            pass


def available_languages() -> dict[str, str]:
    """Return the {code: native name} map of supported languages."""
    return dict(LANGUAGES)


def t(key: str, **kwargs) -> str:
    """Translate ``key`` into the active language.

    Falls back to English, then to the key itself if untranslated. Any
    ``kwargs`` are applied with ``str.format`` so placeholders like
    ``{name}`` are filled in.
    """
    lang = get_language()
    entry = TRANSLATIONS.get(key)
    if entry is None:
        text = key
    else:
        text = entry.get(lang) or entry.get(DEFAULT_LANG) or key
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            pass
    return text


def add_listener(callback: Callable[[], None]) -> None:
    """Register a callback invoked after every :func:`set_language` change."""
    if callback not in _listeners:
        _listeners.append(callback)


def remove_listener(callback: Callable[[], None]) -> None:
    if callback in _listeners:
        _listeners.remove(callback)
