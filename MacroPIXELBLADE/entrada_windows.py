"""Teclado, mouse, atalhos e janela em foco no Windows."""
import ctypes

import pydirectinput

try:
    import keyboard
except ImportError:
    keyboard = None

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

try:  # timer do Windows em 1 ms (senão time.sleep(0.01) dorme ~15 ms)
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass

pydirectinput.PAUSE = 0
TEM_ATALHOS = keyboard is not None

keyDown = pydirectinput.keyDown
keyUp = pydirectinput.keyUp
mouseDown = pydirectinput.mouseDown
mouseUp = pydirectinput.mouseUp


def janela_ativa():
    """Título da janela em foco, em minúsculas."""
    janela = ctypes.windll.user32.GetForegroundWindow()
    titulo = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(janela, titulo, 256)
    return titulo.value.lower()


def jogo_em_foco():
    # título exato: uma aba de navegador com "Roblox" no nome não conta
    return janela_ativa().strip() == "roblox"


def ouvir_atalhos(atalhos):
    """atalhos = {"F6": funcao}. Sem o pacote `keyboard`, fica só o botão da janela."""
    if keyboard:
        for tecla, funcao in atalhos.items():
            keyboard.add_hotkey(tecla.lower(), funcao)
