"""Contrato del lenguaje de animacion unificado de los tres menus.

El menu "crece" desde el centro: escala 0.92 -> 1 con rebote sutil
(OutBack overshoot 1.2) al abrir, InCubic al cerrar. Y baja de entrada
14 px. AppMenu abre con un fundido de opacidad de 220 ms (20 ms más que
el fundido original) y anima escala/posición en 240 ms (20 ms más rápido
que el resto); el contenido acompana escalonado (tiles, rail, panel).
SecondMenu y PowerMenu: abrir 260 ms; cierre 170 ms: agil.

La sombra del borde es estatica (0.38): se probo un brillo que llegaba
70 ms tarde y no se apreciaba, asi que se descarto.

Ademas las ventanas de menu se cargan bajo demanda: si el Loader las
recreara al abrir, el componente naceria ya en reposo y ningun Behavior
tendria nada que animar. AppMenu se mantiene caliente y mapeado en la
pantalla del atajo para no repetir la sincronia de escena (~100 ms) al
abrir; los otros dos siguen montandose solo al abrir/cerrar.
"""

import re
from pathlib import Path

WAVE_STEP_MS = 10
MAX_WAVE_MS = 150
RAIL_STEP_MS = 45

APPMENU = Path("modules/appmenu/AppMenu.qml")
SECONDMENU = Path("modules/secondmenu/SecondMenu.qml")
POWERMENU = Path("modules/bar/PowerMenu.qml")
BAR = Path("modules/bar/Bar.qml")


def source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def card_block(path: Path, marker: str, end: str | None = None) -> str:
    text = source(path)
    start = text.index(marker)
    text = text[start:]
    if end is not None:
        return text[:text.index(end)]
    return text[:20000]


def grid_block() -> str:
    text = source(APPMENU)
    start = text.index("delegate: Item {")
    return text[start:text.index("Keys.onEscapePressed", start)]


def loader_block(component: str) -> str:
    bar = source(BAR)
    at = bar.index(f"sourceComponent: {component}")
    start = bar.rindex("Loader {", 0, at)
    return bar[start:bar.index("}", at)]


def test_los_tres_menus_declaran_tiempos_abrir_y_cerrar() -> None:
    for path, expected_open in (
        (APPMENU, 240),
        (SECONDMENU, 260),
        (POWERMENU, 260),
    ):
        text = source(path)
        assert re.search(
            rf"readonly property int animOpen: {expected_open}\b", text
        ), f"{path}: falta animOpen: {expected_open}"
        assert re.search(r"readonly property int animClose: 170\b", text), (
            f"{path}: falta animClose: 170"
        )


def test_la_tarjeta_crece_desde_el_centro_con_rebote() -> None:
    for path, marker, end in (
        (APPMENU, "id: card", "id: searchBox"),
        (SECONDMENU, "id: card", "MultiEffect"),
        (POWERMENU, "id: content", "Fase de despedida"),
    ):
        block = card_block(path, marker, end)
        easing_cond = "easing.type: root.active ? Easing.OutBack : Easing.InCubic"
        assert "0.92" in block, f"{path}: la tarjeta debe partir de 0.92"
        assert easing_cond in block, (
            f"{path}: falta OutBack al abrir / InCubic al cerrar"
        )
        assert "easing.overshoot: 1.2" in block, (
            f"{path}: el rebote sutil debe ser overshoot 1.2"
        )
        assert re.search(r"y: root\.active \? 0 : 14\b", block), (
            f"{path}: falta el desplazamiento de 14 px"
        )


def test_el_menu_de_apps_recupera_el_fundido_20_ms_mas_largo() -> None:
    block = card_block(APPMENU, "id: card", "id: searchBox")
    assert "opacity: root.active ? 1 : 0" in block, (
        "AppMenu debe fundir la tarjeta al abrir y al cerrar"
    )
    assert "Behavior on opacity" in block, (
        "AppMenu debe animar la opacidad de entrada"
    )
    assert "duration: root.active ? 220 : root.animClose" in block, (
        "el fundido de opacidad de AppMenu debe durar 220 ms al abrir"
    )
    assert "easing.type: Easing.OutCubic" in block, (
        "el fundido de AppMenu debe conservar OutCubic"
    )
    for path, marker, end in (
        (SECONDMENU, "id: card", "MultiEffect"),
        (POWERMENU, "id: content", "Fase de despedida"),
    ):
        block = card_block(path, marker, end)
        assert "duration: root.active ? 200 : root.animClose" in block, (
            f"{path}: la opacidad debe correr 200 ms al abrir"
        )


def test_la_sombra_del_borde_es_estatica() -> None:
    for path in (APPMENU, SECONDMENU):
        text = source(path)
        assert "shadowOpacity: 0.38" in text, (
            f"{path}: la sombra debe quedarse fija en 0.38"
        )
        assert "Behavior on shadowOpacity" not in text, (
            f"{path}: el brillo animado se descarto, no volver a meterlo"
        )


def test_los_menus_no_oscurecen_el_escritorio() -> None:
    for path in (APPMENU, SECONDMENU):
        assert "id: scrim" not in source(path), (
            f"{path}: el menu ya no lleva velo negro al abrir"
        )


def test_los_tiles_del_menu_de_apps_entran_en_ola_con_micro_pop() -> None:
    grid = grid_block()
    wave = f"Math.min(index * {WAVE_STEP_MS}, {MAX_WAVE_MS})"
    assert wave in grid, "falta la ola capped de los tiles"
    assert "root.active ?" in grid, "la ola debe anularse al cerrar"
    assert re.search(r"easing\.overshoot: 1\.0[1-9]", grid), (
        "los tiles deben entrar con micro-pop"
    )


def test_el_menu_de_sesion_conserva_su_scrim_fuerte_y_farewell() -> None:
    text = source(POWERMENU)
    assert "scrim.opacity = 0.52" in text, "el scrim 0.52 del farewell no se toca"
    assert "farewellHold" in text, "el menu de sesion conserva su farewell"


def test_el_submenu_acompana_con_rail_y_panel() -> None:
    text = source(SECONDMENU)
    assert f"index * {RAIL_STEP_MS}" in text, "falta el desfase del rail"
    assert "panelLoader" in text, "el panel debe tener lift propio"
    assert re.search(r"y: root\.active \? 0 : 16\b", text), (
        "el panel se asienta desde 16 px"
    )


def test_los_menus_se_montan_solo_cuando_hacen_falta() -> None:
    # PowerMenu y SecondMenu se cargan bajo demanda al abrirse y se destruyen
    # al cerrarse. AppMenu se queda precalentado y mapeado en la pantalla del
    # atajo (~34 MB) para evitar el coste de compilar/mapear en cada apertura;
    # aun así el Loader no usa `active: true` y respeta la pantalla.
    for component in ("PowerMenu", "SecondMenu"):
        block = loader_block(component)
        assert "active: true" not in block, (
            f"el Loader de {component} no debe montar la ventana siempre"
        )
        assert ".opened" in block, (
            f"el Loader de {component} debe montarse al abrir"
        )
        assert ".closing" in block, (
            f"el Loader de {component} debe seguir vivo durante el cierre"
        )
    app = loader_block("AppMenu")
    assert "active: true" not in app
    assert "bar.warmAppMenu" in app, "AppMenu debe precalentarse en su pantalla"
    assert ".opened" in app and ".closing" in app, (
        "AppMenu debe seguir cubriendo apertura y cierre en otras pantallas"
    )
    for path in (APPMENU, SECONDMENU, POWERMENU):
        text = source(path)
        assert "property bool armed: false" in text, (
            f"{path}: falta el retraso de un turno para la animacion de entrada"
        )
        assert "root.armed = true" in text, f"{path}: armed nunca se enciende"


def test_los_menus_solo_se_mapean_en_la_pantalla_que_abrio() -> None:
    for path in (SECONDMENU, POWERMENU):
        assert "root.menuState.activeScreen === root.menuScreen" in source(path), (
            f"{path}: el menu debe mapearse solo en su pantalla"
        )
    app = source(APPMENU)
    assert "visible: true" in app, (
        "AppMenu queda mapeado en caliente para no pagar la sincronia al abrir"
    )
    assert "(root.opened || root.closing)" in app, (
        "la mascara de entrada de AppMenu debe vaciarse al cerrar"
    )
    # La pantalla llega como valor plano (menuScreen): leer `screen` dentro
    # del menu re-resuelve la ventana y el binding de `visible` cyclicalia.
    bar = source(BAR)
    assert bar.count("menuScreen: bar.modelData") == 3, (
        "la barra debe pasar su pantalla a los tres menus"
    )
    assert "warmAppMenu: modelData === shellRoot.appMenuScreen()" in source(
        Path("shell.qml")
    ), "la barra caliente debe ser la pantalla del atajo"


def test_el_cierre_no_espera_mas_de_lo_que_dura_la_animacion() -> None:
    for path in (APPMENU, SECONDMENU, POWERMENU):
        assert re.search(
            r"id: closeTimer\s*\n\s*interval: root\.animClose \+ 20", source(path)
        ), f"{path}: closeTimer debe esperar animClose + 20"
