"""A short illustrated introduction to the desktop Settings."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QFont, QGuiApplication, QKeySequence, QPainter, QPen, QRadialGradient, QShortcut,
)
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from osia import i18n
from osia.gui.navigation_icons import paint_nav_icon
from osia.gui.theme import PALETTES, get_theme_manager
from osia.onboarding import mark_onboarding_handled


_SLIDES = {
    "en": (
        ("Open Settings", "Click the capsule to open OSIA. Select the gear in the bottom bar."),
        ("Set the interface language", "In General, open Language and choose the language you want. The interface updates right away."),
        ("Pick a theme", "Open Themes in General. Select a color to preview it on the interface."),
        ("Choose a time format", "In General, choose a 12-hour or 24-hour clock. Conversation timestamps use that format."),
        ("Connect ChatGPT", "In Settings → Models, select ChatGPT. Click Connect with ChatGPT and finish signing in through your browser."),
        ("Add an API provider", "In Settings → Models, choose an API provider such as DeepSeek. Enter your key in its card and save it."),
        ("Models, commands and context", "Use the sparkle below to choose a model. Type / in chat to access commands. Type @ and select a past conversation to add its context to your next message."),
        ("Open a provider’s list", "Select a provider card to see its models. If your provider is missing, check its connection in Settings → Models."),
        ("Select the model", "Click Use beside the model you want. The Active label confirms your selection for new messages."),
        ("Set Thinking when available", "Use the small gear beside a model to see its Thinking options. Start with Auto when it is offered."),
        ("Choose a voice provider", "In Settings → Voice, choose the provider that speaks OSIA’s replies. The local Kokoro option works with no API key."),
        ("Set up speech recognition", "In Voice, find the speech-to-text section and choose a provider. Press Ctrl+Alt+P to try manual listening."),
        ("Show or hide the capsule", "The capsule visibility switch is in General. Ctrl+Alt+O opens the OSIA window when the capsule is hidden."),
        ("Check for updates", "Open Updates in Settings to see the installed version. Use the check button to look for a newer version."),
    ),
    "fr": (
        ("Ouvre les paramètres", "Clique sur la capsule pour ouvrir OSIA. Sélectionne la roue dentée dans la barre du bas."),
        ("Choisis la langue de l’interface", "Dans Général, ouvre Langue et sélectionne celle que tu veux. L’interface se met à jour immédiatement."),
        ("Choisis un thème", "Ouvre Thèmes dans Général. Sélectionne une couleur pour voir le résultat sur l’interface."),
        ("Règle l’affichage de l’heure", "Dans Général, choisis le format 12 h ou 24 h. Les heures des discussions suivent ce format."),
        ("Connecte ChatGPT", "Dans Paramètres → Modèles, choisis ChatGPT. Clique sur « Se connecter avec ChatGPT » et termine la connexion dans le navigateur."),
        ("Ajoute un fournisseur API", "Dans Paramètres → Modèles, choisis un fournisseur API comme DeepSeek. Saisis ta clé dans sa fiche et enregistre-la."),
        ("Modèles, commandes et contexte", "Choisis le modèle avec l’étoile en bas. Tape / dans le chat pour accéder aux commandes. Tape @ puis choisis une discussion passée pour ajouter son contexte au prochain message."),
        ("Affiche les modèles d’un fournisseur", "Clique sur la carte d’un fournisseur pour voir sa liste. S’il manque, vérifie sa connexion dans Paramètres → Modèles."),
        ("Sélectionne le modèle", "Clique sur Utiliser à côté du modèle voulu. Le badge Actif confirme ton choix pour les nouveaux messages."),
        ("Règle le niveau de réflexion", "La petite roue à côté d’un modèle ouvre ses options de réflexion. Commence par Auto si l’option est proposée."),
        ("Choisis le fournisseur de voix", "Dans Paramètres → Voix, choisis le fournisseur qui lit les réponses d’OSIA. L’option locale Kokoro fonctionne sans clé API."),
        ("Règle la reconnaissance vocale", "Dans Voix → Fournisseurs Whisper, choisis un fournisseur. Appuie sur Ctrl+Alt+P pour tester l’écoute."),
        ("Affiche ou masque la capsule", "L’interrupteur de la capsule se trouve dans Général. Ctrl+Alt+O ouvre la fenêtre OSIA lorsque la capsule est masquée."),
        ("Vérifie les mises à jour", "Dans Paramètres → Mises à jour, vois la version installée. Lance la recherche pour savoir si une nouvelle version est disponible."),
    ),
    "de": (
        ("Einstellungen öffnen", "Klicken Sie auf die Kapsel, um OSIA zu öffnen. Wählen Sie unten das Zahnrad."),
        ("Sprache einstellen", "Wählen Sie unter „Allgemein“ bei „Sprache“ die gewünschte Sprache. Die Oberfläche wechselt sofort."),
        ("Design auswählen", "Öffnen Sie unter „Allgemein“ die Designs. Wählen Sie eine Farbe aus, um sie direkt in OSIA zu sehen."),
        ("Uhrzeit formatieren", "Wählen Sie unter „Allgemein“ das 12- oder 24-Stunden-Format. Die Uhrzeiten im Chat folgen dieser Einstellung."),
        ("ChatGPT verbinden", "Wählen Sie unter „Einstellungen“ → „Modelle“ den Anbieter ChatGPT aus. Klicken Sie auf „Mit ChatGPT verbinden“ und melden Sie sich im Browser an."),
        ("API-Anbieter hinzufügen", "Wählen Sie unter „Einstellungen“ → „Modelle“ einen API-Anbieter wie DeepSeek aus. Geben Sie Ihren Schlüssel ein und speichern Sie ihn."),
        ("Modelle und Chatbefehle", "Mit dem Stern unten wählen Sie ein Modell aus. Tippen Sie / für Befehle oder @, um eine frühere Unterhaltung als Kontext hinzuzufügen."),
        ("Modelle anzeigen", "Wählen Sie die Karte eines Anbieters aus. Fehlt der Anbieter, prüfen Sie die Verbindung unter „Einstellungen“ → „Modelle“."),
        ("Modell auswählen", "Klicken Sie beim gewünschten Modell auf „Verwenden“. „Aktiv“ zeigt an, welches Modell neue Nachrichten bearbeitet."),
        ("Denkaufwand einstellen", "Das Zahnrad neben einem Modell zeigt die verfügbaren Denkoptionen. Beginnen Sie mit „Auto“, falls angeboten."),
        ("Stimme auswählen", "Wählen Sie unter „Einstellungen“ → „Stimme“ einen Anbieter für die Sprachausgabe. Kokoro läuft lokal ohne API-Schlüssel."),
        ("Spracherkennung einrichten", "Wählen Sie in den Spracheinstellungen einen Anbieter für die Spracherkennung. Mit Strg+Alt+P testen Sie die manuelle Aufnahme."),
        ("Kapsel ein- oder ausblenden", "Unter „Allgemein“ schalten Sie die Kapsel ein oder aus. Mit Strg+Alt+O öffnen Sie OSIA auch bei ausgeblendeter Kapsel."),
        ("Nach Updates suchen", "Unter „Einstellungen“ → „Updates“ finden Sie die installierte Version. Klicken Sie auf „Nach Updates suchen“."),
    ),
    "es": (
        ("Abre los ajustes", "Pulsa la cápsula para abrir OSIA. Selecciona el engranaje de la barra inferior."),
        ("Elige el idioma", "En General, abre Idioma y elige el que prefieras. La interfaz cambia al instante."),
        ("Elige un tema", "En General, abre Temas. Selecciona un color para ver cómo queda en la interfaz."),
        ("Configura la hora", "En General, elige el formato de 12 o 24 horas. Las horas de los mensajes se mostrarán en ese formato."),
        ("Conecta ChatGPT", "En Ajustes → Modelos, elige ChatGPT en el menú de proveedores. Pulsa «Conectar con ChatGPT» y termina de iniciar sesión en el navegador."),
        ("Añade un proveedor de API", "En Ajustes → Modelos, elige un proveedor de API, como DeepSeek. Introduce la clave en su ficha y guárdala."),
        ("Modelos, comandos y contexto", "Elige un modelo con la estrella de la barra inferior. Escribe / para ver los comandos o @ para añadir el contexto de otra conversación al próximo mensaje."),
        ("Consulta los modelos", "Pulsa la tarjeta de un proveedor para ver sus modelos. Si no aparece, revisa su conexión en Ajustes → Modelos."),
        ("Selecciona el modelo", "Pulsa «Usar» junto al modelo que quieras. La etiqueta «Activo» indica qué modelo recibirá tus nuevos mensajes."),
        ("Configura el razonamiento", "Pulsa el pequeño engranaje junto al modelo para ver sus opciones de razonamiento. Empieza por «Auto» si está disponible."),
        ("Elige un proveedor de voz", "En Ajustes → Voz, elige qué proveedor leerá las respuestas de OSIA. Kokoro funciona en el equipo sin clave API."),
        ("Configura el reconocimiento de voz", "En Voz, elige un proveedor en la sección de transcripción. Pulsa Ctrl+Alt+P para probar la escucha manual."),
        ("Muestra u oculta la cápsula", "Cambia la visibilidad de la cápsula en General. Ctrl+Alt+O abre OSIA incluso si la cápsula está oculta."),
        ("Busca actualizaciones", "Abre Actualizaciones en Ajustes para ver la versión instalada. Pulsa «Buscar actualizaciones» para comprobar si hay una nueva."),
    ),
    "ja": (
        ("設定を開く", "カプセルをクリックして OSIA を開き、下部の歯車を選びます。"),
        ("表示言語を設定する", "「一般」の「言語」で表示言語を選びます。画面の表示がすぐに切り替わります。"),
        ("テーマを選ぶ", "「一般」で「テーマ」を開きます。色を選ぶと、画面でそのまま確認できます。"),
        ("時刻の表示を選ぶ", "「一般」で 12 時間制または 24 時間制を選びます。会話の時刻にも反映されます。"),
        ("ChatGPT に接続する", "「設定」→「モデル」でプロバイダーから ChatGPT を選びます。「ChatGPT に接続」をクリックしてブラウザーでログインします。"),
        ("API プロバイダーを追加する", "「設定」→「モデル」で DeepSeek などの API プロバイダーを選びます。カードに API キーを入力して保存します。"),
        ("モデル、コマンド、会話の参照", "下部の星からモデルを選べます。チャットに / を入力するとコマンドが表示されます。@ で過去の会話を選ぶと、次のメッセージでその内容を参照できます。"),
        ("モデル一覧を開く", "プロバイダーのカードを選ぶとモデル一覧が表示されます。プロバイダーがない場合は「設定」→「モデル」で接続を確認してください。"),
        ("モデルを選ぶ", "使いたいモデルの「使用」をクリックします。「使用中」の表示が付いたモデルが新しいメッセージに応答します。"),
        ("推論を設定する", "モデルの横の歯車を開くと、利用可能な推論オプションが表示されます。「自動」があれば、まずはそれを選んでください。"),
        ("音声のプロバイダーを選ぶ", "「設定」→「音声」で、OSIA の回答を読み上げるプロバイダーを選びます。ローカルの Kokoro は API キーなしで使えます。"),
        ("音声認識を設定する", "「音声」の音声認識欄でプロバイダーを選びます。Ctrl+Alt+P で手動の音声入力を試せます。"),
        ("カプセルの表示を切り替える", "「一般」でカプセルの表示を切り替えます。非表示でも Ctrl+Alt+O で OSIA を開けます。"),
        ("アップデートを確認する", "「設定」→「アップデート」でインストール済みのバージョンを確認できます。「アップデートを確認」で新しいバージョンを探します。"),
    ),
    "zh": (
        ("打开设置", "点击胶囊打开 OSIA，然后选择底栏中的齿轮图标。"),
        ("设置界面语言", "在“常规”中打开“语言”，选择你需要的语言。界面会立即切换。"),
        ("选择主题", "在“常规”中打开“主题”，选择一种颜色即可查看界面效果。"),
        ("选择时间格式", "在“常规”中选择 12 小时制或 24 小时制。对话中的时间也会采用这一格式。"),
        ("连接 ChatGPT", "在“设置”→“模型”中，从服务商菜单选择 ChatGPT。点击“连接 ChatGPT”，然后在浏览器中完成登录。"),
        ("添加 API 服务商", "在“设置”→“模型”中选择 DeepSeek 等 API 服务商。在对应卡片中输入密钥并保存。"),
        ("模型、命令和上下文", "点击底栏的星形图标选择模型。在聊天框输入 / 查看命令，或输入 @ 选择以前的对话，将其作为下一条消息的上下文。"),
        ("查看服务商的模型", "选择服务商卡片即可查看模型列表。若找不到服务商，请在“设置”→“模型”中检查连接。"),
        ("选择模型", "点击目标模型旁边的“使用”。“使用中”标签表示新消息将由该模型处理。"),
        ("设置推理选项", "点击模型旁的小齿轮，查看可用的推理选项。若有“自动”，建议先用这个选项。"),
        ("选择语音服务商", "在“设置”→“语音”中选择朗读 OSIA 回复的服务商。本地 Kokoro 无需 API 密钥。"),
        ("设置语音识别", "在“语音”的语音识别部分选择服务商。按 Ctrl+Alt+P 试用手动语音输入。"),
        ("显示或隐藏胶囊", "在“常规”中切换胶囊显示状态。即使胶囊已隐藏，也可以按 Ctrl+Alt+O 打开 OSIA。"),
        ("检查更新", "在“设置”中打开“更新”，查看已安装的版本。点击“检查更新”即可查找新版本。"),
    ),
}

class _SettingsIllustration(QWidget):
    """Draw the control to look for without loading any real account or settings data."""

    def __init__(self):
        super().__init__()
        self.setObjectName("guideIllustration")
        self._step = 0

    def set_step(self, step: int) -> None:
        self._step = step
        self.update()

    def paintEvent(self, event) -> None:
        palette = get_theme_manager().palette
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            scale = min(self.width() / 440, self.height() / 188, 1.5)
            painter.scale(scale, scale)
            glow = QRadialGradient(QPointF(), 100)
            glow.setColorAt(0, palette.color("primary", 68))
            glow.setColorAt(1, palette.color("primary", 0))
            painter.save()
            painter.scale(2.35, 1)
            painter.fillRect(QRectF(-100, -100, 200, 200), QBrush(glow))
            painter.restore()
            painter.translate(-210, -90)
            self._draw_example(painter, palette)
        finally:
            painter.end()

    def _draw_example(self, painter, palette) -> None:
        step = self._step
        color = palette.color
        accent = color("primary")
        ink = color("text")
        quiet = color("muted_text")

        def panel(x, y, w, h, fill, *, radius=11, border=None):
            painter.setPen(Qt.PenStyle.NoPen if border is None else QPen(border, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        def label(x, y, w, h, text, *, size=15, tint=ink, bold=False, left=False):
            font = QFont(self.font())
            font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
            font.setPixelSize(size)
            painter.setFont(font)
            while size > 10 and painter.fontMetrics().horizontalAdvance(text) > w - 4:
                size -= 1
                font.setPixelSize(size)
                painter.setFont(font)
            painter.setPen(tint)
            align = Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignHCenter
            )
            painter.drawText(QRectF(x, y, w, h), align, text)

        def control(x, y, w, text, *, selected=False):
            panel(x, y, w, 42, color("primary", 33 if selected else 12),
                  border=color("primary", 160) if selected else None)
            label(x + 6, y, w - 12, 42, text, tint=accent if selected else ink, bold=selected)

        def keys(letter):
            for x, w, key in ((100, 65, "Ctrl"), (181, 56, "Alt"), (253, 54, letter)):
                control(x, 100, w, key, selected=key == letter)

        def navigation(active):
            for index, name in enumerate(("conv", "models", "settings", "osia")):
                x = 117 + index * 62
                if name == active:
                    panel(x - 24, 91, 48, 50, color("primary", 38))
                    panel(x - 9, 134, 18, 2.5, accent, radius=1.25)
                paint_nav_icon(painter, name, x, 114, 23, accent if name == active else quiet)

        panel(24, 12, 372, 156, color("elevated_surface"), radius=23,
              border=color("primary", 40))
        if step == 0:
            panel(143, 34, 134, 37, color("background"), radius=19)
            label(143, 34, 134, 37, "OSIA", size=16, tint=accent, bold=True)
            navigation("settings")
            return
        if step == 6:
            panel(65, 34, 290, 42, color("primary", 12), radius=20)
            label(82, 34, 26, 42, "/", size=20, tint=accent, bold=True)
            label(110, 34, 34, 42, "@", size=18, tint=accent, bold=True)
            label(144, 34, 180, 42, i18n.t("nav.conversations"), size=13, tint=quiet, left=True)
            navigation("models")
            return

        general = i18n.t("settings.cat.general")
        models = i18n.t("settings.cat.models")
        voice = i18n.t("settings.cat.voice")
        route, heading = {
            1: (general, i18n.t("settings.language")),
            2: (general, i18n.t("theme.section")),
            3: (general, i18n.t("settings.time_format")),
            4: (models, "ChatGPT"),
            5: (models, "DeepSeek"),
            7: (i18n.t("nav.models"), i18n.t("settings.choose_provider")),
            8: (i18n.t("nav.models"), "DeepSeek"),
            9: (i18n.t("nav.models"), i18n.t("reasoning.thinking")),
            10: (voice, i18n.t("settings.voice_providers")),
            11: (voice, i18n.t("settings.whisper_providers")),
            12: (general, i18n.t("settings.capsule")),
            13: (i18n.t("nav.settings"), i18n.t("updates.title")),
        }[step]
        paint_nav_icon(painter, "models" if step in (7, 8, 9) else "settings", 63, 44, 16, accent)
        label(81, 31, 284, 26, route, size=13, tint=accent, bold=True, left=True)
        label(54, 59, 312, 31, heading, size=19, bold=True, left=True)

        if step == 1:
            control(54, 100, 312, i18n.available_languages()[i18n.get_language()], selected=True)
            label(325, 99, 34, 38, "⌄", size=18, tint=accent)
        elif step == 2:
            for index, theme in enumerate(PALETTES.values()):
                x = 78 + 53 * index
                if palette.key == theme.key:
                    panel(x - 21, 100, 42, 42, color("surface"), radius=21, border=accent)
                panel(x - 16, 105, 32, 32, theme.color("primary"), radius=16)
        elif step == 3:
            control(54, 100, 151, i18n.t("settings.time_format_12h"))
            control(215, 100, 151, i18n.t("settings.time_format_24h"), selected=True)
        elif step == 4:
            control(54, 100, 312, i18n.t("chatgpt_account.connect"), selected=True)
        elif step == 5:
            control(54, 100, 172, "••••  ••••  ••••")
            control(236, 100, 130, i18n.t("provider.save"), selected=True)
        elif step == 7:
            control(54, 100, 151, "DeepSeek", selected=True)
            control(215, 100, 151, "ChatGPT")
        elif step == 8:
            label(54, 100, 186, 42, "DeepSeek Flash", left=True)
            control(240, 100, 126, i18n.t("models.use"), selected=True)
        elif step == 9:
            panel(54, 100, 44, 42, color("primary", 30))
            paint_nav_icon(painter, "settings", 76, 121, 21, accent)
            control(109, 100, 111, i18n.t("reasoning.auto"), selected=True)
            control(230, 100, 136, i18n.t("reasoning.high"))
        elif step == 10:
            control(54, 100, 150, "Kokoro", selected=True)
            painter.setPen(QPen(accent, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for index, height in enumerate((5, 12, 22, 9, 27, 38, 17, 7, 19, 30, 21, 8, 5)):
                x = 228 + index * 11
                painter.drawLine(QPointF(x, 121 - height / 2), QPointF(x, 121 + height / 2))
        elif step == 11:
            keys("P")
        elif step == 12:
            panel(310, 63, 52, 26, accent, radius=13)
            panel(339, 66, 20, 20, color("background"), radius=10)
            keys("O")
        elif step == 13:
            control(54, 100, 312, i18n.t("updates.check"), selected=True)


class GuideSlideshowDialog(QDialog):
    """Show one illustration and a short explanation per step."""

    handled = Signal(str)
    SLIDE_COUNT = len(_SLIDES["en"])

    def __init__(
        self, parent: QWidget | None = None, *,
        automatic: bool = False, state_path: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._automatic = automatic
        self._state_path = state_path
        self._handled = False
        self._index = 0
        self._theme = get_theme_manager()
        self.setObjectName("onboardingDialog")
        self.setMinimumSize(440, 330)
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        self.resize(
            min(720, area.width() - 32) if area is not None else 720,
            min(480, area.height() - 44) if area is not None else 480,
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 24, 28, 26)
        outer.setSpacing(16)
        self._illustration = _SettingsIllustration()
        outer.addWidget(self._illustration, 1)

        footer = QHBoxLayout()
        self._footer = footer
        footer.setSpacing(20)
        copy = QVBoxLayout()
        copy.setSpacing(5)
        self._step_label = QLabel()
        self._step_label.setObjectName("guideStep")
        copy.addWidget(self._step_label)
        self._title = QLabel()
        self._title.setObjectName("guideTitle")
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setWordWrap(True)
        copy.addWidget(self._title)
        self._caption = QLabel()
        self._caption.setObjectName("guideCaption")
        self._caption.setTextFormat(Qt.TextFormat.PlainText)
        self._caption.setWordWrap(True)
        copy.addWidget(self._caption)
        footer.addLayout(copy, 1)
        self._next = QPushButton("→")
        self._next.setObjectName("guideNext")
        self._next.setFlat(True)
        self._next.setFixedSize(58, 56)
        self._next.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next.setShortcut(QKeySequence(Qt.Key.Key_Right))
        self._next.clicked.connect(self._advance)
        self._previous = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        self._previous.activated.connect(self._retreat)
        footer.addWidget(self._next, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(footer)

        self._theme.theme_changed.connect(self._apply_style)
        i18n.add_listener(self._render)
        self.destroyed.connect(lambda: i18n.remove_listener(self._render))
        self._apply_style()
        self._render()

    def _render(self) -> None:
        title, caption = _SLIDES.get(i18n.get_language(), _SLIDES["en"])[self._index]
        self.setWindowTitle(i18n.t("guide.window_title"))
        self._step_label.setText(f"{self._index + 1:02d} / {self.SLIDE_COUNT:02d}")
        self._title.setText(title)
        self._caption.setText(caption)
        self._fit_copy()
        self._illustration.set_step(self._index)
        self._illustration.setAccessibleName(title)
        self._illustration.setAccessibleDescription(caption)
        self._previous.setEnabled(self._index > 0)
        label = i18n.t("guide.finish" if self._index == self.SLIDE_COUNT - 1 else "guide.next")
        self._next.setAccessibleName(label)
        shortcuts = f"{label} (→)"
        if self._index:
            shortcuts += f" · {i18n.t('guide.previous')} (←)"
        self._next.setAccessibleDescription(shortcuts)
        self._next.setToolTip(shortcuts)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_next"):
            self._fit_copy()

    def _fit_copy(self) -> None:
        """Reserve the measured text height before scaling the illustration."""
        compact = self.width() < 540 or self.height() < 390
        layout = self.layout()
        margins = (20, 12, 16, 14) if compact else (32, 24, 28, 26)
        layout.setContentsMargins(*margins)
        layout.setSpacing(8 if compact else 16)
        self._footer.setSpacing(12 if compact else 20)
        width = self.width() - margins[0] - margins[2] - self._footer.spacing() - self._next.width()
        for label in (self._title, self._caption):
            label.setMinimumHeight(max(0, label.heightForWidth(width)))

    def _retreat(self) -> None:
        if self._index > 0:
            self._index -= 1
            self._render()

    def _advance(self) -> None:
        if self._index + 1 < self.SLIDE_COUNT:
            self._index += 1
            self._render()
        else:
            self.accept()

    def done(self, result: int) -> None:
        if not self._handled:
            self._handled = True
            outcome = "completed" if result == QDialog.DialogCode.Accepted else "closed"
            if self._automatic:
                try:
                    mark_onboarding_handled(outcome, self._state_path)
                except OSError:
                    pass
            self.handled.emit(outcome)
        super().done(result)

    def _apply_style(self, _key: str = "") -> None:
        palette = self._theme.palette
        self.setStyleSheet(f"""
            QDialog#onboardingDialog {{
                background: {palette.background};
                font-family: "Segoe UI", "Helvetica Neue", "Noto Sans", sans-serif;
            }}
            QLabel#guideStep {{
                color: {palette.primary};
                font-size: 11px;
                font-weight: 600;
            }}
            QLabel#guideTitle {{
                color: {palette.text};
                font-size: 22px;
                font-weight: 600;
            }}
            QLabel#guideCaption {{
                color: {palette.muted_text};
                font-size: 14px;
            }}
            QPushButton#guideNext {{
                color: {palette.primary};
                background: transparent;
                border: none;
                padding: 0;
                font-family: "Segoe UI", "Helvetica Neue", "Noto Sans", sans-serif;
                font-size: 39px;
            }}
            QPushButton#guideNext:hover, QPushButton#guideNext:focus {{
                color: {palette.text};
            }}
        """)
        self._illustration.update()


__all__ = ["GuideSlideshowDialog"]
