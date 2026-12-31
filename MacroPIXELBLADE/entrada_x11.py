"""Teclado, mouse, atalhos e janela em foco no X11 (substitui pydirectinput + keyboard do Windows).

Cada uso tem a sua conexão com o X: a do macro (teclas e foco) e a da thread dos atalhos.
"""
import threading
import time

from Xlib import X, XK, display, error
from Xlib.ext import xtest

TEM_ATALHOS = True
_trava = threading.RLock()
_d = display.Display()


def _codigo(d, nome):
    return d.keysym_to_keycode(XK.string_to_keysym(nome))


def _enviar(tipo, detalhe):
    with _trava:
        xtest.fake_input(_d, tipo, detalhe)
        _d.sync()


def keyDown(tecla):
    _enviar(X.KeyPress, _codigo(_d, tecla))


def keyUp(tecla):
    _enviar(X.KeyRelease, _codigo(_d, tecla))


def mouseDown():
    _enviar(X.ButtonPress, 1)


def mouseUp():
    _enviar(X.ButtonRelease, 1)


def janela_ativa():
    """Classe (WM_CLASS) da janela em foco, em minúsculas. Vazio se não der para saber."""
    with _trava:
        try:
            raiz = _d.screen().root
            prop = raiz.get_full_property(_d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
            if prop and prop.value and prop.value[0]:
                janela = _d.create_resource_object("window", prop.value[0])
            else:  # sem gerenciador de janelas
                janela = _d.get_input_focus().focus
            while hasattr(janela, "get_wm_class"):
                classe = janela.get_wm_class()
                if classe:
                    return " ".join(classe).lower()
                janela = janela.query_tree().parent
        except (error.XError, AttributeError):
            pass  # a janela fechou no meio da consulta
        return ""


def ouvir_atalhos(atalhos):
    """atalhos = {"F6": funcao}. Funciona com qualquer janela em foco, sem root.

    Consulta o teclado a cada 20 ms e chama a função quando a tecla é apertada.
    """
    d = display.Display()
    codigos = {_codigo(d, nome): funcao for nome, funcao in atalhos.items()}

    def laco():
        antes = set()
        while True:
            mapa = d.query_keymap()
            agora = {c for c in codigos if mapa[c // 8] & (1 << (c % 8))}
            for c in agora - antes:
                codigos[c]()
            antes = agora
            time.sleep(0.02)

    threading.Thread(target=laco, daemon=True).start()


def jogo_em_foco():
    """Sober (ou outro cliente com "roblox" na classe da janela) está em foco?"""
    ativa = janela_ativa()
    return "sober" in ativa or "roblox" in ativa
