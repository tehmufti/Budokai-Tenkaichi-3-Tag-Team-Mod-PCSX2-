"""The player's guide: "First steps" (shown once after an install, at the first Play) and "How to play online".

The text is built from the player's own saved settings (mod-settings.json), so the buttons it names are the ones
the game uses now (menu switch, target switch, lock-off, takeover) and switched-off features are left out.
The first Play shows it once: Play runs `player_guide.py --first-run`, which shows the window only while the
settings profile lacks the marker `first_run_guide_shown`, and sets the marker before the window opens.
Reopen it any time: Mod Settings (the Guide and How to play online buttons), `player_guide.py --page online`,
and the online lobby's "How to play online" button. English and Spanish follow the saved language.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = 'first_run_guide_shown'
PAGES = ('guide', 'online')
DEFAULT_PORT = 47400

# (English, Spanish). Values in braces are filled from the settings and the installation's launcher names.
T = {
    'window': ('Tag Team Mod guide', 'Guía de Tag Team Mod'),
    'tab.guide': ('First steps', 'Primeros pasos'),
    'tab.online': ('How to play online', 'Cómo jugar en línea'),
    'close': ('Close', 'Cerrar'),
    'reopen': ('Reopen this guide any time: {settings} > Guide.', 'Vuelve a abrir esta guía cuando quieras: {settings} > Guía.'),
    # First steps
    'h.menus': ('Modded Modes', 'Modos del mod'),
    'menus.open': ('At the game\'s own main menu, press {menu} to open Modded Modes (team battles, free-for-all, '
                   'co-op, training, the Tag Team Tournament, the Fighter Gauntlet and the Royal Rumble). Press {menu} '
                   'again for the '
                   'original menu.',
                   'En el menú principal del juego, pulsa {menu} para abrir los Modos del mod (combates por equipos, '
                   'todos contra todos, cooperativo, entrenamiento, el Torneo por parejas, el Desafío de luchadores y '
                   'la Batalla real). '
                   'Pulsa {menu} otra vez para volver al menú original.'),
    'menus.off': ('Modded Modes are turned off: turn them on in {settings} > Menus.',
                  'Los Modos del mod están desactivados: actívalos en {settings} > Menús.'),
    'menus.settings': ('Mod Settings: in game, Modded Modes > Mod Settings; outside the game, {settings}.',
                       'Ajustes del mod: en el juego, Modos del mod > Ajustes del mod; fuera del juego, {settings}.'),
    'h.controls': ('The mod\'s own controls', 'Controles propios del mod'),
    'target.tap': ('Switch target: tap {button}.', 'Cambiar de objetivo: pulsa {button}.'),
    'target.hold': ('Switch target: hold {button} for {seconds} s, then release.',
                    'Cambiar de objetivo: mantén {button} {seconds} s y suelta.'),
    'target.stick': ('While locked on, flick the right stick to pick a target; left/right steps around you.',
                     'Con un objetivo fijado, mueve el stick derecho para elegir otro; izquierda/derecha recorre a tu alrededor.'),
    'target.stick_held': ('Hold {button} and flick the right stick to pick a target.',
                          'Mantén {button} y mueve el stick derecho para elegir objetivo.'),
    'lockoff': ('Lock off: hold {button} for {seconds} s; tap it again to lock on.',
                'Quitar el objetivo: mantén {button} {seconds} s; vuelve a pulsarlo para fijarlo.'),
    'revive': ('Revive: stand inside the ring around a fallen teammate for {seconds} s. It costs {cost} blast stocks '
               '(not ki). Not in free-for-all.',
               'Revivir: quédate dentro del círculo de un compañero caído {seconds} s. Cuesta {cost} barras de '
               'Blast (no ki). No en todos contra todos.'),
    'takeover': ('Takeover: after defeat, watch a living CPU teammate and press {takeover} to take it over. Not in '
                 'free-for-all or CPU-only matches.',
                 'Tomar el control: tras ser derrotado, observa a un aliado CPU vivo y pulsa {takeover} para '
                 'controlarlo. No en todos contra todos ni en combates solo CPU.'),
    'tag': ('Tag attack (offline team matches): when your tag meter and an ally\'s are full and you both target the '
            'same enemy, press Charge Ki + Triangle + Left (stick or D-pad). A CPU ally accepts by itself; a human ally '
            'accepts with the same input.',
            'Ataque en pareja (combates por equipos sin conexión): con tu medidor de pareja y el de un aliado llenos '
            'y el mismo enemigo como objetivo, pulsa Cargar ki + Triángulo + Izquierda (stick o cruceta). Un aliado CPU '
            'acepta solo; un aliado humano acepta con la misma combinación.'),
    'fusion': ('Fusion: use the game\'s own fusion technique when your fusion partner is on your team; a human partner '
               'agrees by pressing R3. {settings} > Fusion sets the shared controls and the Fusion Dance time limit.',
               'Fusión: usa la técnica de fusión del propio juego cuando tu compañero de fusión está en tu equipo; un '
               'compañero humano acepta pulsando R3. {settings} > Fusión define los controles compartidos y el '
               'tiempo límite de la Danza de la fusión.'),
    'h.help': ('If something goes wrong', 'Si algo falla'),
    'help.code': ('If something stops, the {play} window shows a block that starts with a code such as '
                  '[TTM-CHECK-10]. Copy that block when you ask for help.',
                  'Si algo se detiene, la ventana de {play} muestra un bloque que empieza por un código como '
                  '[TTM-CHECK-10]. Cópialo cuando pidas ayuda.'),
    # How to play online
    'h.need': ('What every player needs', 'Lo que necesita cada jugador'),
    'need.same': ('The same Tag Team Mod release, installed with the same game disc (BT3 USA, Europe or Japan, or BT4 '
                  'English or Spanish). Different releases or discs cannot share a room.',
                  'La misma versión de Tag Team Mod, instalada con el mismo disco (BT3 de EE. UU., Europa o Japón, o '
                  'BT4 en inglés o español). Versiones o discos distintos no pueden compartir sala.'),
    'need.pad': ('A controller (or the keyboard: Advanced > Input device).',
                 'Un mando (o el teclado: Avanzado > Dispositivo de entrada).'),
    'h.host': ('Host (one PC)', 'Anfitrión (un PC)'),
    'host.1': ('1. Start {online}.', '1. Abre {online}.'),
    'host.2': ('2. Click "Open a room". The lobby shows your address: send it to the other players (add :port if you '
               'changed the port from {port}).',
               '2. Pulsa "Abrir una sala". La sala muestra tu dirección: envíala a los demás (añade :puerto si '
               'cambiaste el puerto {port}).'),
    'host.3': ('3. Optional: a room password under Advanced.', '3. Opcional: una contraseña de sala en Avanzado.'),
    'host.4': ('4. Pick the characters, stage, music and rules, wait for the players to press READY, then start.',
               '4. Elige personajes, escenario, música y reglas, espera a que los jugadores pulsen LISTO y empieza.'),
    'h.join': ('Join (every other PC)', 'Unirse (los demás PC)'),
    'join.1': ('1. Start {online} and click "Join a room".', '1. Abre {online} y pulsa "Unirse a una sala".'),
    'join.2': ('2. Enter the host\'s address (IP or name, e.g. 192.168.1.20 or 192.168.1.20:47400) and the password '
               'if there is one.',
               '2. Escribe la dirección del anfitrión (IP o nombre, p. ej. 192.168.1.20 o 192.168.1.20:47400) y la '
               'contraseña si la hay.'),
    'join.3': ('3. You enter as a spectator: click "Play this fighter" on a free fighter, then press READY. Fighters '
               'nobody plays are CPUs.',
               '3. Entras como espectador: pulsa "Jugar con este luchador" en un luchador libre y luego LISTO. Los '
               'luchadores que nadie juega son CPU.'),
    'h.connect': ('Connection help', 'Ayuda con la conexión'),
    'connect.lan': ('Same home network: use the host\'s local address (192.168.x.x). Allow Python through the '
                    'Windows firewall when asked.',
                    'Misma red de casa: usa la dirección local del anfitrión (192.168.x.x). Permite Python en el '
                    'firewall de Windows cuando lo pida.'),
    'connect.internet': ('Over the internet: the host forwards port {port} for BOTH TCP and UDP on the router, or '
                         'everyone joins the same VPN (Tailscale, ZeroTier or Radmin VPN) and uses the host\'s VPN '
                         'address.',
                         'Por internet: el anfitrión abre el puerto {port} en TCP Y UDP en el router, o todos se unen '
                         'a la misma VPN (Tailscale, ZeroTier o Radmin VPN) y usan la dirección VPN del anfitrión.'),
    'connect.codes': ('TTM-NET-01/02/34: different releases (the older PC runs the updater). TTM-NET-06: different '
                      'disc. TTM-NET-10/11: check the address, the firewall and both port protocols. TTM-NET-17: '
                      'wrong password or rule.',
                      'TTM-NET-01/02/34: versiones distintas (el PC con la más antigua usa el actualizador). '
                      'TTM-NET-06: disco distinto. TTM-NET-10/11: revisa la dirección, el firewall y los dos '
                      'protocolos del puerto. TTM-NET-17: contraseña o regla incorrecta.'),
    'connect.display': ('Your renderer, resolution, window size and full screen are your own: Advanced in the lobby.',
                        'El renderizador, la resolución, el tamaño de ventana y la pantalla completa son tuyos: '
                        'Avanzado en la sala.'),
    'connect.more': ('More: online/README - Play online.txt (Spanish: online/LEAME - Jugar en linea.txt).',
                     'Más: online/LEAME - Jugar en linea.txt (inglés: online/README - Play online.txt).'),
}


def say(key, language='en', **values):
    english, spanish = T[key]
    return (spanish if language == 'es' else english).format(**values)


def button_name(value):
    try:
        import input_binding
        return input_binding.LABELS.get(value, str(value).upper())
    except Exception:  # noqa: BLE001
        return str(value).upper()


def launcher_names():
    names = {'play': 'Play', 'mod_settings': 'Mod settings', 'play_online': 'Play online'}
    try:
        import localization
        for key in ('play', 'mod_settings'):
            names[key] = localization.entry(key) or names[key]
    except Exception:  # noqa: BLE001
        pass
    # The online launcher sits beside Play with the same extension (install_player.windows_scripts/linux_scripts).
    suffix = Path(names['play']).suffix
    names['play_online'] = 'Play online' + (suffix if suffix in ('.cmd', '.sh') else '')
    return names


def guide_sections(settings, language='en', names=None):
    """[(heading, [paragraph, ...]), ...] for "First steps", from the saved settings."""
    s = settings if isinstance(settings, dict) else {}
    names = names or launcher_names()
    ms = names['mod_settings']
    menus = [say('menus.open', language, menu=button_name(s.get('menu_toggle_button', 'select')))
             if s.get('native_mode_menu_enabled', True) else say('menus.off', language, settings=ms),
             say('menus.settings', language, settings=ms)]
    controls = []
    button = button_name(s.get('lockon_switch_button', 'r3'))
    seconds = s.get('lockon_hold_seconds', 0.5)
    controls.append(say('target.tap', language, button=button) if not seconds else
                    say('target.hold', language, button=button, seconds=f'{float(seconds):g}'))
    if s.get('lockon_right_stick', True):
        if s.get('lockon_right_stick_mode') == 'right_stick_alone':
            controls.append(say('target.stick', language))
        elif str(s.get('lockon_switch_button', 'r3')).lower() != 'r3':
            controls.append(say('target.stick_held', language, button=button))
    if s.get('lockoff_enabled', True):
        controls.append(say('lockoff', language, button=button_name(s.get('lockoff_button', 'l3')),
                            seconds=f"{float(s.get('lockoff_hold_seconds', 0.5)):g}"))
    if s.get('revive_enabled', False):
        controls.append(say('revive', language, seconds=f"{float(s.get('revive_channel_seconds', 4.0)):g}",
                            cost=s.get('revive_stock_cost', 4)))
    if s.get('spectator_takeover_enabled', True):
        # Square, or L2+Square when Square is the target switch (hint_lines and the in-match prompt say the same).
        square = s.get('lockon_switch_button') == 'square'
        takeover = ('L2 + ' + button_name('square')) if square else button_name('square')
        controls.append(say('takeover', language, takeover=takeover))
    if s.get('tag_team_rush_enabled', True):
        controls.append(say('tag', language))
    if s.get('fusion_enabled', True):
        controls.append(say('fusion', language, settings=ms))
    return [(say('h.menus', language), menus), (say('h.controls', language), controls),
            (say('h.help', language), [say('help.code', language, play=names['play']),
                                       say('reopen', language, settings=ms)])]


def online_sections(language='en', names=None, port=DEFAULT_PORT):
    names = names or launcher_names()
    online = names['play_online']
    return [(say('h.need', language), [say('need.same', language), say('need.pad', language)]),
            (say('h.host', language), [say('host.1', language, online=online), say('host.2', language, port=port),
                                       say('host.3', language), say('host.4', language)]),
            (say('h.join', language), [say('join.1', language, online=online), say('join.2', language),
                                       say('join.3', language)]),
            (say('h.connect', language), [say('connect.lan', language), say('connect.internet', language, port=port),
                                          say('connect.codes', language), say('connect.display', language),
                                          say('connect.more', language)])]


def plain_text(sections):
    lines = []
    for heading, paragraphs in sections:
        lines += [heading, *('  ' + p for p in paragraphs), '']
    return '\n'.join(lines).rstrip() + '\n'


def load_settings(path=None):
    try:
        import mod_settings
        return mod_settings.load_settings(path)
    except Exception:  # noqa: BLE001 - the guide must never stop Play
        return {}


def language_of(settings):
    return 'es' if isinstance(settings, dict) and settings.get('language') == 'es' else 'en'


def first_run_due(settings):
    return isinstance(settings, dict) and settings.get(MARKER) is not True


def mark_shown(path=None):
    import mod_settings
    mod_settings.save_settings({MARKER: True}, path)


def show(parent=None, page='guide', settings=None):
    """The guide window (both pages as tabs, `page` in front). With a parent it is a child window of it."""
    import tkinter as tk
    from tkinter import ttk
    settings = load_settings() if settings is None else settings
    language = language_of(settings)
    names = launcher_names()
    window = tk.Toplevel(parent) if parent is not None else tk.Tk()
    window.title(say('window', language))
    window.geometry('760x600')
    window.minsize(520, 380)
    notebook = ttk.Notebook(window)
    notebook.pack(fill='both', expand=True, padx=10, pady=(10, 0))
    tabs = {}
    for name, sections in (('guide', guide_sections(settings, language, names)),
                           ('online', online_sections(language, names))):
        frame = ttk.Frame(notebook)
        text = tk.Text(frame, wrap='word', font=('Segoe UI', 10), padx=14, pady=10, relief='flat', cursor='arrow')
        bar = ttk.Scrollbar(frame, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        text.pack(side='left', fill='both', expand=True)
        text.tag_configure('heading', font=('Segoe UI', 12, 'bold'), spacing1=10, spacing3=4)
        text.tag_configure('body', spacing3=6, lmargin1=8, lmargin2=8)
        for heading, paragraphs in sections:
            text.insert('end', heading + '\n', 'heading')
            for paragraph in paragraphs:
                text.insert('end', paragraph + '\n', 'body')
        text.configure(state='disabled')
        notebook.add(frame, text=say('tab.' + name, language))
        tabs[name] = frame
    notebook.select(tabs.get(page, tabs['guide']))
    ttk.Button(window, text=say('close', language), command=window.destroy).pack(anchor='e', padx=10, pady=10)
    window.bind('<Escape>', lambda _: window.destroy())
    if parent is None:
        window.mainloop()
    return window


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--first-run', action='store_true', help='Show the guide only if it was never shown here')
    parser.add_argument('--page', choices=PAGES, default='guide')
    parser.add_argument('--print', action='store_true', help='Print the text instead of opening a window')
    args = parser.parse_args(argv)
    settings = load_settings()
    if args.first_run:
        if not first_run_due(settings):
            return 0
        try:
            mark_shown()   # first: a window that cannot open never comes back at every Play
        except (OSError, ValueError):
            return 0
    language = language_of(settings)
    if args.print:
        sections = guide_sections(settings, language) if args.page == 'guide' else online_sections(language)
        sys.stdout.write(plain_text(sections))
        return 0
    try:
        show(page=args.page, settings=settings)
    except Exception as error:  # noqa: BLE001 - no display (Tk missing, headless): the guide is optional
        print(f'The guide could not open: {error}', file=sys.stderr)
        return 0
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
