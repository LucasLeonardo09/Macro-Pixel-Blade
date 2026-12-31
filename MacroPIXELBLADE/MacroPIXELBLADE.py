"""PB Macro - by DrimGPO

Macro de pesca para Pixel Blade (Roblox): barra ISCA, bolas verdes (várias ao mesmo tempo) e bola cinza.
Windows e Linux (X11 + Sober). F6 liga/desliga, F8 salva um diagnóstico.
O macro só age com o Roblox em foco.
"""
import glob
import json
import logging
import math
import os
import queue
import random
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import customtkinter as ctk
import cv2
import mss
import numpy as np

if sys.platform == "win32":
    import entrada_windows as entrada
else:
    import entrada_x11 as entrada


def _pasta_dados():
    """%APPDATA%\\PBMacro no Windows, ~/.config/PBMacro no Linux."""
    base = (os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
            or os.path.expanduser("~/.config"))
    pasta = os.path.join(base, "PBMacro")
    try:
        os.makedirs(pasta, exist_ok=True)
    except Exception:
        pasta = base
    return pasta


PASTA_DIAG = os.path.join(_pasta_dados(), "diagnostico")
os.makedirs(PASTA_DIAG, exist_ok=True)
registro = logging.getLogger("pbmacro")
registro.setLevel(logging.INFO)
_saida = RotatingFileHandler(os.path.join(PASTA_DIAG, "macro.log"), maxBytes=1_000_000,
                             backupCount=2, encoding="utf-8")
_saida.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(message)s", "%H:%M:%S"))
registro.addHandler(_saida)

TITULO = "PB Macro - by DrimGPO"
AZUL = "#3b8ed0"
VERDE, VERDE_H = "#27ae60", "#2ecc71"
VERMELHO, VERMELHO_H = "#c0392b", "#e74c3c"
ESCALA = 0.5  # fator de redução da imagem para a visão computacional

ATRASO_INPUT = 0.03   # s: tempo do jogo para reagir ao keyUp (compensado na previsão)
IGNORAR_FANTASMA = 0.9  # s: depois de soltar, ignora o anel-fantasma no mesmo lugar
JANELA_CINZA = 2.5      # s: a bola cinza só vale até este tempo depois da última bola verde
ATRASO_ISCA_PADRAO = 40  # ms: do aperto do E até o jogo registrar (ajustável no slider)
DELTA_VIS_PADRAO = 0.6   # % de enchimento (depois do contato; negativo = antes) em que soltar o E
LAT_FLASH_PADRAO = 0.025  # s: atraso inicial keyUp -> resultado na tela (o macro mede o real)
CALIBRACAO_ARQ = os.path.join(_pasta_dados(), "calibracao.json")  # o macro aprende o ponto de soltura e guarda aqui

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# faixas HSV (OpenCV: H 0-180, S/V 0-255)
# anel: verde vivo e claro. O gramado do mapa também é verde, mas mais escuro/menos vivo
# (V~95-120, S~95-125); o anel tem S>=140 e V>=175, então o corte abaixo separa os dois.
ANEL_VERDE_LO, ANEL_VERDE_HI = np.array([48, 130, 150]), np.array([74, 255, 255])
# disco que enche: verde-claro (H~66, S~90, V~235). O fundo/gramado atrás do anel vazio fica
# em V~100-145, então V>=200 evita contar o cenário como "disco".
DISCO_LO, DISCO_HI = np.array([58, 60, 200]), np.array([74, 255, 255])


class Parar(Exception):
    pass


class SemFoco(Exception):
    pass


def salvar_diagnostico(tela, motivo):
    """Salva a tela com o que a visão encontrou desenhado por cima (tudo fica só no seu PC)."""
    bgra = tela.grab()
    img = cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)
    small = reduzir(bgra)
    bolas = achar_bolas_verdes(small)
    cinza = achar_bola_cinza(small)
    isca = achar_isca(small, ESCALA * tela.fator)

    def p(x, y):
        return int(x / ESCALA), int(y / ESCALA)

    for b in bolas:
        cv2.circle(img, p(*b["centro"]), int(b["raio"] / ESCALA), (0, 0, 255), 2)
        cv2.putText(img, f"verde {b['fill']:.0%}", p(*b["centro"]), 0, 0.7, (0, 0, 255), 2)
    if cinza:
        cv2.circle(img, p(*cinza["centro"]), int(cinza["raio"] / ESCALA), (255, 0, 255), 2)
        cv2.putText(img, f"cinza {cinza['pontos']:.2f}", p(*cinza["centro"]), 0, 0.7, (255, 0, 255), 2)
    if isca:
        y, meia = isca["y"], isca["h"] / 2
        cv2.rectangle(img, p(isca["trilho"][0], y - meia), p(isca["trilho"][1], y + meia), (255, 255, 0), 2)
        cv2.rectangle(img, p(isca["bloco"][0], y - meia), p(isca["bloco"][1], y + meia), (0, 0, 255), 2)

    for velho in sorted(glob.glob(os.path.join(PASTA_DIAG, "*.png")), key=os.path.getmtime)[:-18]:
        os.remove(velho)  # guarda só os 10 últimos diagnósticos (2 imagens cada)
    nome = time.strftime("%H%M%S") + f"-{motivo}"
    cv2.imwrite(os.path.join(PASTA_DIAG, nome + ".png"), cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR))
    cv2.imwrite(os.path.join(PASTA_DIAG, nome + "-marcado.png"), img)
    resumo = (f"diagnóstico {nome}: tela {img.shape[1]}x{img.shape[0]}, verdes={len(bolas)}, "
              f"cinza={'sim' if cinza else 'não'}, isca={'sim' if isca else 'não'}, "
              f"janela ativa='{entrada.janela_ativa()}'")
    registro.info(resumo)
    return resumo


# ---------- visão ----------
class Tela:
    """Captura da tela. Cada thread deve criar a sua própria instância."""

    def __init__(self):
        self.sct = mss.mss()
        self.box = self.sct.monitors[1]  # primeiro monitor
        self.fator = self.box["width"] / 1920.0  # tamanhos de referência são de uma tela 1920x1080

    def grab(self):
        """Frame completo em BGRA (sem cópia)."""
        shot = self.sct.grab(self.box)
        return np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)

    def regiao(self, left, top, width, height):
        """Captura só um retângulo (coordenadas do monitor) em RGB: bem mais rápido que a tela toda."""
        shot = self.sct.grab({"left": self.box["left"] + int(left), "top": self.box["top"] + int(top),
                              "width": int(width), "height": int(height)})
        bgra = np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)

    def regiao_bgra(self, left, top, width, height):
        """Como `regiao`, mas devolve BGRA sem converter (a leitura de precisão converte só o que precisa)."""
        shot = self.sct.grab({"left": self.box["left"] + int(left), "top": self.box["top"] + int(top),
                              "width": int(width), "height": int(height)})
        return np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)

    def pequena(self):
        """Frame já reduzido (ESCALA) em RGB, pronto para a detecção."""
        return reduzir(self.grab())

    def fechar(self):
        try:
            self.sct.close()
        except Exception:
            pass


def reduzir(bgra):
    small = cv2.resize(bgra, None, fx=ESCALA, fy=ESCALA, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGRA2RGB)


def _preenchimento(hsv, cx, cy, raio):
    """Quanto do anel já foi preenchido pelo disco verde-claro (0.0 a 1.0)."""
    h_s, w_s = hsv.shape[:2]
    r_ref = 0.86 * raio
    x0, x1 = max(0, int(cx - r_ref)), min(w_s, int(cx + r_ref) + 1)
    y0, y1 = max(0, int(cy - r_ref)), min(h_s, int(cy + r_ref) + 1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    yy, xx = np.ogrid[y0:y1, x0:x1]
    dentro = (xx - cx) ** 2 + (yy - cy) ** 2 <= r_ref ** 2
    pixels = cv2.inRange(hsv[y0:y1, x0:x1], DISCO_LO, DISCO_HI).astype(bool) & dentro
    return min(1.0, math.sqrt(pixels.sum() / math.pi) / r_ref)


def _cobertura(mask, cx, cy, r):
    """Fração dos 48 raios que encontram verde de anel numa faixa fina ao redor de r.

    Serve para confirmar que existe mesmo um anel redondo ali, mesmo que parte dele esteja
    escondida por texto/personagem (aí a cobertura cai, mas continua alta para um anel real).
    """
    h_s, w_s = mask.shape[:2]
    rhos = np.arange(0.88 * r, 1.14 * r, 1.0)
    achou = 0
    angulos = np.linspace(0, 2 * math.pi, 48, endpoint=False)
    for ang in angulos:
        xs = (cx + rhos * math.cos(ang)).astype(int)
        ys = (cy + rhos * math.sin(ang)).astype(int)
        ok = (xs >= 0) & (xs < w_s) & (ys >= 0) & (ys < h_s)
        if ok.any() and mask[ys[ok], xs[ok]].any():
            achou += 1
    return achou / len(angulos)


def _montar_bola(hsv, mask_verde, cx, cy, raio):
    # tem que ser um anel (o miolo não pode ser verde saturado sólido: é o "flash" do Perfeito)
    r = int(raio * 0.36)
    miolo = mask_verde[max(0, int(cy) - r):int(cy) + r + 1, max(0, int(cx) - r):int(cx) + r + 1]
    if miolo.size > 0 and (cv2.countNonZero(miolo) / miolo.size) > 0.55:
        return None
    return {
        "box": (cx - raio, cy - raio, 2 * raio, 2 * raio),
        "centro": (cx, cy),
        "raio": raio,
        "fill": _preenchimento(hsv, cx, cy, raio),
    }


def achar_bolas_verdes(small):
    """Bolas verdes (anel verde de tamanho fixo + disco interno que enche).

    Retorna lista (maior primeiro) de dicts com centro/raio em pixels da imagem
    reduzida e 'fill' = fração do anel preenchida pelo disco (0..1).

    Dois passos:
      1) contornos: rápido, serve quando o anel aparece inteiro;
      2) Hough no mask verde: serve quando o anel está parcialmente escondido (texto
         "PESCA AUTOMATICA", personagem, ícone "E"), caso em que o contorno vira só
         um pedaço do anel e o centro/raio saem errados.
    """
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    mask_verde = cv2.inRange(hsv, ANEL_VERDE_LO, ANEL_VERDE_HI)
    mask_unida = cv2.morphologyEx(mask_verde, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    contornos, _ = cv2.findContours(mask_unida, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    h_s, w_s = small.shape[:2]
    min_d = max(18, int(w_s * 0.025))
    max_d = int(w_s * 0.25)
    bolas = []
    sobrou_pedaco = False

    for cnt in contornos:
        if cv2.contourArea(cnt) < 25:
            continue
        x, y, w, h = cv2.boundingRect(cnt)
        redondo = min_d <= min(w, h) <= max_d and 0.85 < w / h < 1.18
        if (y + h) > h_s * 0.95 or not redondo:
            sobrou_pedaco = True   # pedaço de anel (ou ruído): o Hough confere depois
            continue
        cx, cy = x + w / 2, y + h / 2
        raio = max(w, h) / 2
        if _cobertura(mask_verde, cx, cy, raio) < 0.70:
            sobrou_pedaco = True
            continue
        b = _montar_bola(hsv, mask_verde, cx, cy, raio)
        if b:
            bolas.append(b)

    if sobrou_pedaco:
        grande = cv2.resize(cv2.GaussianBlur(mask_verde, (5, 5), 1.0), None, fx=0.5, fy=0.5,
                            interpolation=cv2.INTER_AREA)
        circulos = cv2.HoughCircles(grande, cv2.HOUGH_GRADIENT, dp=1, minDist=max(8, min_d // 3),
                                    param1=60, param2=14,
                                    minRadius=max(4, min_d // 4), maxRadius=max_d // 4 + 2)
        if circulos is not None:
            for cx, cy, r in circulos[0][:20]:
                cx, cy, r = cx * 2.0, cy * 2.0, r * 2.0
                if (cy + r) > h_s * 0.95 or not (min_d / 2 <= r <= max_d / 2):
                    continue
                if any(math.hypot(cx - b["centro"][0], cy - b["centro"][1])
                       < 0.6 * max(r, b["raio"]) for b in bolas):
                    continue
                # o raio do Hough pega a linha do meio da faixa fina: procura o raio externo
                melhor = max(((_cobertura(mask_verde, cx, cy, rr), rr)
                              for rr in (r * 0.95, r, r * 1.05, r * 1.1)), key=lambda t: t[0])
                if melhor[0] < 0.60:
                    continue
                b = _montar_bola(hsv, mask_verde, cx, cy, melhor[1])
                if b:
                    bolas.append(b)

    bolas.sort(key=lambda b: -b["raio"])
    return bolas


def _pontuar_anel_cinza(hsv, cx, cy, r):
    """Fração de raios (36) que cruzam um aro claro COM contorno escuro.

    Se o aro for verde saturado (anel de bola verde), devolve 0: não é a bola cinza.
    O verde que sobe por dentro da bola cinza fica longe da maioria dos raios,
    então não atrapalha.
    """
    h_s, w_s = hsv.shape[:2]
    rhos = np.arange(0.78 * r, 1.25 * r, 1.0)
    ok = verdes = 0
    for ang in np.linspace(0, 2 * math.pi, 36, endpoint=False):
        xs = np.clip((cx + rhos * math.cos(ang)).astype(int), 0, w_s - 1)
        ys = np.clip((cy + rhos * math.sin(ang)).astype(int), 0, h_s - 1)
        h, s, v = hsv[ys, xs, 0], hsv[ys, xs, 1], hsv[ys, xs, 2]
        verde = (h >= 48) & (h <= 74) & (s >= 130) & (v >= 150)
        if verde.sum() >= 3:
            verdes += 1
        if ((v >= 180) & (s <= 95)).any() and (v <= 95).any():
            ok += 1
    if verdes / 36.0 > 0.45:
        return 0.0
    return ok / 36.0


def achar_bola_cinza(small, minimo=0.85):
    """Bola cinza ("TOQUE"): anel claro de contorno escuro, centralizado acima do personagem."""
    h_s, w_s = small.shape[:2]
    x0, x1 = int(w_s * 0.34), int(w_s * 0.66)
    y0, y1 = int(h_s * 0.18), int(h_s * 0.68)
    roi = small[y0:y1, x0:x1]

    gray = cv2.GaussianBlur(cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY), (5, 5), 1.2)
    min_r, max_r = int(w_s * 0.03), int(w_s * 0.09)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=max(10, min_r),
                               param1=100, param2=22, minRadius=min_r, maxRadius=max_r)
    if circles is None:
        return None

    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
    melhor = None
    for cx, cy, r in circles[0][:15]:
        pontos = _pontuar_anel_cinza(hsv, float(cx), float(cy), float(r))
        if pontos >= minimo and (melhor is None or pontos > melhor["pontos"]):
            melhor = {"centro": (float(cx) + x0, float(cy) + y0), "raio": float(r),
                      "pontos": pontos}
    return melhor


# ---------- minigame da barra "ISCA" ----------
def achar_isca(rgb, k):
    """Minigame novo: uma barra escura com um BLOCO VERDE parado e um MARCADOR branco fino que vai
    e volta. Aperta-se E quando o marcador está dentro do bloco.

    `rgb` é a imagem (já reduzida) e `k` é quanto ela está reduzida em relação a uma tela
    1920x1080 (todos os tamanhos abaixo são de referência 1080p e multiplicados por k).
    Retorna dict com bloco=(x0,x1), trilho=(x0,x1), y, h e marcador (x ou None), ou None.
    """
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    verde = cv2.inRange(hsv, np.array([50, 110, 170]), np.array([75, 255, 255]))
    # o marcador branco corta o bloco ao meio quando passa por cima: costura na horizontal
    verde = cv2.morphologyEx(verde, cv2.MORPH_CLOSE, np.ones((1, max(3, int(6 * k) | 1)), np.uint8))
    contornos, _ = cv2.findContours(verde, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h_img, w_img = hsv.shape[:2]

    for c in contornos:
        x, y, w, h = cv2.boundingRect(c)
        if not (9 * k <= h <= 30 * k) or w < 12 * k or not (1.2 <= w / h <= 9):
            continue
        if cv2.contourArea(c) < 0.7 * w * h:   # tem que ser um retângulo cheio
            continue
        yc = y + h // 2
        linha = hsv[yc]
        v, sat = linha[:, 2], linha[:, 1]
        # o miolo do trilho é quase preto (V~14); a moldura do painel é bem mais clara (V~60-120)
        trilho = (v < 35) | ((linha[:, 0] >= 50) & (linha[:, 0] <= 75) & (sat >= 110)) | \
                 ((sat < 60) & (v > 200))

        def varrer(passo, x_ini):
            x_, gap, ultimo = x_ini, 0, x_ini
            while 0 <= x_ < w_img and abs(x_ - x_ini) < 220 * k:
                if trilho[x_]:
                    ultimo, gap = x_, 0
                else:
                    gap += 1
                    if gap > 2:
                        break
                x_ += passo
            return ultimo

        tx0, tx1 = varrer(-1, x), varrer(1, x + w - 1)
        if (tx1 - tx0) < max(3.0 * w, 50 * k):
            continue

        faixa = hsv[y:y + h, tx0:tx1 + 1]
        branco = (faixa[:, :, 2] >= 225) & (faixa[:, :, 1] < 50)
        cols = np.nonzero(branco.sum(axis=0) >= max(3, 0.6 * h))[0]
        marcador = float(tx0 + cols.mean()) if len(cols) else None
        return {"bloco": (x, x + w), "trilho": (tx0, tx1), "y": yc, "h": h, "marcador": marcador}
    return None


class ControladorIsca:
    """Decide o instante de apertar o E.

    Prevê onde o marcador estará quando o E chegar no jogo (velocidade das últimas amostras, com
    "rebote" nas pontas do trilho) e aperta quando essa posição prevista CRUZA o meio do bloco.
    Apertar no meio (e não na entrada do bloco) deixa folga para os dois lados se o atraso variar.
    """

    def __init__(self):
        self.hist = []
        self.t_press = -9.0
        self.t_inicio = None
        self.d_ant = None
        self.bloco_ant = None

    def atualizar(self, isca, t, atraso):
        if self.t_inicio is None:
            self.t_inicio = t
        x = isca["marcador"]
        if x is None:
            return False
        bx0, bx1 = isca["bloco"]
        tx0, tx1 = isca["trilho"]
        larg_b = max(1.0, bx1 - bx0)
        meio = (bx0 + bx1) / 2.0

        # bloco novo (mudou de lugar): recomeça o histórico
        if self.bloco_ant is None or abs(bx0 - self.bloco_ant[0]) > 4 or abs(bx1 - self.bloco_ant[1]) > 6:
            self.hist, self.d_ant = [], None
        self.bloco_ant = (bx0, bx1)

        self.hist = [(tt, xx) for tt, xx in self.hist if t - tt < 0.12]
        self.hist.append((t, x))
        v = 0.0
        t0, x0 = self.hist[0]
        if t - t0 > 0.012:
            v = (x - x0) / (t - t0)

        p = x + v * atraso
        larg = max(1.0, float(tx1 - tx0))
        u = (p - tx0) % (2 * larg)
        p = tx0 + (u if u <= larg else 2 * larg - u)   # rebate nas pontas

        d = p - meio
        cruzou = self.d_ant is not None and (self.d_ant * d <= 0)
        centrado = abs(d) <= 0.18 * larg_b
        self.d_ant = d

        dist = 0.0 if bx0 <= x <= bx1 else min(abs(x - bx0), abs(x - bx1))
        perto = dist <= abs(v) * atraso + 0.2 * larg_b
        carencia = (t - self.t_inicio) >= 0.3          # a barra acabou de abrir: espera ela firmar
        if (cruzou or centrado) and perto and carencia and (t - self.t_press) > 0.45:
            self.t_press = t
            return True
        return False


# ---------- soltura de precisão da bola verde ----------
class LeitorBola:
    """Lê SÓ a região em volta de uma bola (centenas de leituras/s) e devolve o instante da captura,
    o quanto o disco já encheu (mesma conta da v10.2) e a cor do centro (para ler o resultado)."""

    def __init__(self, tela, cx, cy, raio):
        """cx, cy, raio em pixels da tela cheia."""
        m = int(raio * 1.3)
        W, H = tela.box["width"], tela.box["height"]
        self.tela = tela
        self.left, self.top = max(0, int(cx - m)), max(0, int(cy - m))
        self.w, self.h = max(8, min(W - self.left, 2 * m)), max(8, min(H - self.top, 2 * m))
        self.cx, self.cy = cx - self.left, cy - self.top
        self.r0 = raio
        self.raio_atual = raio
        yy, xx = np.ogrid[:self.h, :self.w]
        d2 = (xx - self.cx) ** 2 + (yy - self.cy) ** 2
        self.circ = ((d2 <= (0.86 * raio) ** 2).astype(np.uint8)) * 255      # onde contar o disco
        self.zona = ((d2 <= (1.2 * raio) ** 2).astype(np.uint8)) * 255       # onde procurar o anel

    def ler(self):
        t0 = time.perf_counter()
        bgra = self.tela.regiao_bgra(self.left, self.top, self.w, self.h)
        t1 = time.perf_counter()
        hsv = cv2.cvtColor(cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR), cv2.COLOR_BGR2HSV)
        # raio ATUAL do anel: em algumas bolas o anel encolhe enquanto o disco enche, e o contato
        # acontece quando o disco encosta no anel de agora (não no tamanho inicial)
        anel = cv2.bitwise_and(cv2.inRange(hsv, ANEL_VERDE_LO, ANEL_VERDE_HI), self.zona)
        ys, xs = np.nonzero(anel)
        raio = self.r0
        if len(xs) > 40:
            raio = max(xs.max() - xs.min() + 1, ys.max() - ys.min() + 1) / 2.0
            raio = min(max(raio, 0.3 * self.r0), 1.15 * self.r0)
        self.raio_atual = raio
        n = cv2.countNonZero(cv2.bitwise_and(cv2.inRange(hsv, DISCO_LO, DISCO_HI), self.circ))
        fill = math.sqrt(n / math.pi) / (0.86 * raio)
        cy, cx = int(self.cy), int(self.cx)
        centro = np.median(hsv[max(0, cy - 4):cy + 5, max(0, cx - 4):cx + 5].reshape(-1, 3), axis=0)
        return 0.5 * (t0 + t1), fill, centro


def resultado_pela_cor(c):
    """Cor do centro da bola depois da soltura: 'P' = flash verde vivo ("Perfeito!"),
    'F' = disco bege ("Fraco"), None = ainda não mudou."""
    h, s, v = float(c[0]), float(c[1]), float(c[2])
    if 8 <= h <= 35 and s >= 70 and v >= 110:
        return "F"
    if 55 <= h <= 76 and s >= 150 and v >= 170:
        return "P"
    return None


def estimar_contato(amostras, lo=0.30, hi=0.80, n=400):
    """Ajusta uma reta (enchimento x tempo) na parte linear e devolve (instante em que a leitura
    chegaria a 100%, velocidade em fração/s). O disco enche em linha reta; perto do fim a leitura
    achata (o disco encosta no contorno escuro), por isso só se usa a faixa 30%-80%. Usa TODAS as
    leituras da faixa (o jogo atualiza a imagem em degraus de 1/60 s; poucas leituras dariam
    uma inclinação ruidosa)."""
    pts = [(t, f) for t, f in amostras if lo <= f <= hi][-n:]
    if pts:   # só os últimos 0,35 s: segue pequenas curvaturas (ex.: anel que encolhe)
        pts = [p for p in pts if p[0] >= pts[-1][0] - 0.35]
    if len(pts) < 6:
        return None
    t = np.array([p[0] for p in pts])
    f = np.array([p[1] for p in pts])
    tm = t.mean()
    m, b = np.polyfit(t - tm, f, 1)
    if m < 0.3:
        return None
    return tm + (1.0 - b) / m, float(m)


class Calibrador:
    """Aprende em que ponto soltar. Usa a medida real de cada bola: quanto do enchimento passou do
    contato quando o E foi solto (delta, em %) e se foi Perfeito ou Fraco. Os Perfeitos marcam o
    miolo da janela; os Fracos mais próximos marcam as bordas. Soltar no centro estimado."""

    def __init__(self, delta0, auto=True):
        self.delta0 = float(delta0)
        self.auto = auto
        self.lat = LAT_FLASH_PADRAO
        self.hist = []          # (delta_ms, perfeito?)
        self.falhas_seguidas = 0
        self.n_lat = 0
        self.carregado = False
        if auto:
            try:
                with open(CALIBRACAO_ARQ, encoding="utf-8") as f:
                    d = json.load(f)
                self.delta0 = float(d["delta"])
                self.lat = float(d.get("lat", self.lat))
                self.carregado = True
            except Exception:
                pass

    def centro(self):
        """Ponto (em %) com a maior taxa de Perfeito, suavizada (núcleo gaussiano de 0,2%): robusto a
        um Fraco/Perfeito fora do lugar. None enquanto houver menos de 2 Perfeitos."""
        ps = [d for d, ok in self.hist if ok]
        if len(ps) < 2:
            return None
        todos = self.hist
        melhor, c_melhor = -1.0, None
        lo, hi = min(d for d, _ in todos) - 0.2, max(d for d, _ in todos) + 0.2
        c = lo
        while c <= hi + 1e-9:
            w_all = w_p = 0.0
            for d, ok in todos:
                w = math.exp(-0.5 * ((d - c) / 0.2) ** 2)
                w_all += w
                if ok:
                    w_p += w
            taxa = (w_p + 0.3) / (w_all + 1.0)     # um pouco de "prior" para não premiar pontos com 1 amostra
            if taxa > melhor + 1e-9:
                melhor, c_melhor = taxa, c
            c += 0.05
        return c_melhor

    def delta_alvo(self):
        """% de enchimento depois do contato em que soltar (valor desta bola)."""
        if not self.auto:
            return self.delta0
        c = self.centro()
        if c is None:   # ainda explorando: espalha em volta do ponto inicial para achar a janela
            amp = 0.4 if self.carregado else 0.5
            if self.falhas_seguidas >= 6:      # nada acertou: alarga a busca (janela longe do padrão)
                amp = min(6.0, amp + 0.8 * (self.falhas_seguidas - 5))
            return self.delta0 + random.uniform(-0.5 * amp, amp)   # mais para depois do contato (os Fracos estão antes)
        return c + random.uniform(-0.25, 0.25)

    def registrar(self, delta_ms, perfeito, lat_medida):
        if 0.005 < lat_medida < 0.30:
            # 1ª medida vale direto (o valor inicial é só um chute); depois média móvel
            self.lat = lat_medida if self.n_lat == 0 else 0.6 * self.lat + 0.4 * lat_medida
            self.n_lat += 1
        self.hist = (self.hist + [(delta_ms, perfeito)])[-40:]
        self.falhas_seguidas = 0 if perfeito else self.falhas_seguidas + 1
        c = self.centro()
        if self.auto and c is not None:
            try:
                with open(CALIBRACAO_ARQ, "w", encoding="utf-8") as f:
                    json.dump({"delta": round(c, 1), "lat": round(self.lat, 4)}, f)
            except Exception:
                pass


# ---------- app ----------
class App:
    def __init__(self, root):
        self.root = root
        root.title(TITULO)
        root.geometry("360x560")
        root.resizable(False, False)
        root.attributes("-topmost", True)

        self.cfg = {}
        self.parar = threading.Event()
        self.thread = None
        self.fila = queue.Queue()
        self.peixes = 0

        ctk.CTkLabel(root, text=TITULO, font=ctk.CTkFont(size=28, weight="bold"))\
            .pack(pady=(16, 6))
        self.lbl_loop = ctk.CTkLabel(root, text="Macro: OFF", text_color=AZUL)
        self.lbl_loop.pack()
        self.lbl_status = ctk.CTkLabel(root, text="Status: Parado", text_color="gray70")
        self.lbl_status.pack(pady=(4, 2))
        self.lbl_peixes = ctk.CTkLabel(root, text="Peixes pescados: 0", text_color="gray70")
        self.lbl_peixes.pack(pady=(0, 10))

        painel = ctk.CTkFrame(root, width=320)
        painel.pack(padx=20, fill="x")
        self.v_vara = self.slider(painel, "Segurar a vara", 0.5, 6, 3.0, "{}: {:.1f} s", 55)
        self.v_ms = self.slider(painel, "Intervalo toques (bola cinza)", 15, 150, 40,
                                "{}: {:.0f} ms", 45)
        self.v_isca = self.slider(painel, "Atraso do E na barra ISCA", 0, 120, ATRASO_ISCA_PADRAO,
                                  "{}: {:.0f} ms", 24)
        self.sw_topo = ctk.CTkSwitch(painel, text="Sempre no topo", command=self.alternar_topo)
        self.sw_topo.select()
        self.sw_topo.pack(pady=(18, 6))
        self.sw_esconder = ctk.CTkSwitch(painel, text="Minimizar ao iniciar")
        self.sw_esconder.select()
        self.sw_esconder.pack(pady=(6, 16))

        self.btn = ctk.CTkButton(root, text="Iniciar (F6)", height=46, fg_color=VERDE,
                                 hover_color=VERDE_H, font=ctk.CTkFont(size=15, weight="bold"),
                                 command=self.alternar)
        self.btn.pack(fill="x", padx=20, pady=14)
        ctk.CTkLabel(root, text="F6 liga/desliga  •  F8 diagnóstico", text_color="gray60",
                     font=ctk.CTkFont(size=11)).pack()

        # os atalhos rodam em outra thread: só enfileiram, quem executa é o Tk
        entrada.ouvir_atalhos({"F6": lambda: self.fila.put(("cmd", "alternar")),
                               "F8": lambda: self.fila.put(("cmd", "diagnosticar"))})
        self.drenar_fila()

    # --- widgets ---
    def slider(self, pai, texto, minimo, maximo, inicial, formato, passos):
        lbl = ctk.CTkLabel(pai, text=formato.format(texto, inicial))
        lbl.pack(pady=(14, 2))
        var = ctk.DoubleVar(value=inicial)
        ctk.CTkSlider(pai, from_=minimo, to=maximo, number_of_steps=passos, variable=var,
                      command=lambda v: lbl.configure(text=formato.format(texto, float(v))))\
            .pack(fill="x", padx=14)
        return var

    def alternar_topo(self):
        self.root.attributes("-topmost", bool(self.sw_topo.get()))

    # --- mensagens vindas da thread ---
    def log(self, msg):
        """Tudo vai para diagnostico/macro.log; na janela aparecem só erros e peixes."""
        registro.info(str(msg))
        if str(msg).startswith("Erro"):
            self.fila.put(("status", str(msg)))
        elif str(msg).startswith("Peixe pescado"):
            self.fila.put(("peixe", None))

    def status(self, msg):
        self.fila.put(("status", msg))

    def drenar_fila(self):
        while not self.fila.empty():
            tipo, msg = self.fila.get()
            if tipo == "peixe":
                self.peixes += 1
                self.lbl_peixes.configure(text=f"Peixes pescados: {self.peixes}")
            elif tipo == "status":
                self.lbl_status.configure(text=f"Status: {msg}")
            elif tipo == "parado":
                self.marcar_parado()
            elif tipo == "cmd":
                getattr(self, msg)()
        self.root.after(100, self.drenar_fila)

    def diagnosticar(self):
        tela = Tela()
        try:
            salvar_diagnostico(tela, "f8")
            self.status("diagnóstico salvo")
        finally:
            tela.fechar()

    # --- controle ---
    def alternar(self):
        if self.thread and self.thread.is_alive():
            self.parar.set()
            return
        self.cfg = {
            "vara": self.v_vara.get(),
            "ms": self.v_ms.get() / 1000,
            "delta": DELTA_VIS_PADRAO,
            "auto": True,
            "isca": self.v_isca.get() / 1000,
        }
        self.parar.clear()
        self.thread = threading.Thread(target=self.rodar, daemon=True)
        self.thread.start()
        self.lbl_loop.configure(text="Macro: ON", text_color=VERDE_H)
        self.btn.configure(text="Parar (F6)", fg_color=VERMELHO, hover_color=VERMELHO_H)
        # a janela cobre o canto esquerdo da tela (onde as bolas podem aparecer)
        if entrada.TEM_ATALHOS and self.sw_esconder.get():
            self.root.iconify()

    def marcar_parado(self):
        self.lbl_loop.configure(text="Macro: OFF", text_color=AZUL)
        self.lbl_status.configure(text="Status: Parado")
        self.btn.configure(text="Iniciar (F6)", fg_color=VERDE, hover_color=VERDE_H)
        self.root.deiconify()

    # --- worker ---
    def checar(self):
        if self.parar.is_set():
            raise Parar
        agora = time.perf_counter()
        if agora - self.t_foco >= 0.1:  # consultar o X custa pouco, mas não a cada leitura
            self.t_foco = agora
            if not entrada.jogo_em_foco():
                raise SemFoco

    def esperar_foco(self):
        self.status("clique no Roblox para continuar")
        self.log(f"Sem foco no Roblox (janela ativa: '{entrada.janela_ativa()}')")
        while not entrada.jogo_em_foco():
            if self.parar.wait(0.2):
                raise Parar
        self.status("começando em 2s")
        if self.parar.wait(2):
            raise Parar

    def esperar(self, s):
        fim = time.time() + s
        while time.time() < fim:
            self.checar()
            time.sleep(0.02)

    def tocar_e(self):
        """Um toque rápido no E."""
        entrada.keyDown("e")
        time.sleep(0.012)
        entrada.keyUp("e")
        time.sleep(self.cfg["ms"])

    def rodar(self):
        tela = None
        try:
            tela = Tela()
            self.cal = Calibrador(self.cfg["delta"], self.cfg["auto"])
            if self.cal.carregado:
                self.log(f"Calibração carregada: soltura {self.cal.delta0:+.1f}% depois do contato")
            self.t_foco = 0.0
            self.log(f"Iniciado: tela {tela.box['width']}x{tela.box['height']}, {self.cfg}")
            while True:
                try:
                    if not entrada.jogo_em_foco():
                        self.esperar_foco()
                    self.ciclo(tela)
                except SemFoco:
                    self.soltar_tudo()
        except Parar:
            pass
        except Exception as e:
            self.log(f"Erro: {e}")
        finally:
            try:
                self.soltar_tudo()
            finally:
                if tela:
                    tela.fechar()
                self.fila.put(("parado", None))

    @staticmethod
    def soltar_tudo():
        entrada.keyUp("e")
        entrada.mouseUp()

    def ciclo(self, tela):
        self.status("lançando a vara")
        entrada.mouseDown()
        try:
            self.esperar(self.cfg["vara"])
        finally:
            entrada.mouseUp()

        # espera a boia cair na água antes de começar a detectar
        self.esperar(0.6)

        self.status("aguardando / bolas verdes")
        if self.minigame(tela):
            self.log("Peixe pescado! Recomeçando...")
            self.esperar(1.5)
        else:
            self.log("Tempo esgotado; lançando novamente.")
            salvar_diagnostico(tela, "tempo-esgotado")

    def fase_cinza(self, tela):
        """Bola cinza: aperta o E exatamente 10 vezes por rodada."""
        self.status("bola cinza -> 10 toques!")
        for rodada in range(1, 4):
            self.log(f"Bola cinza: 10 toques no E (rodada {rodada})")
            for _ in range(10):
                self.checar()
                self.tocar_e()
            self.esperar(0.25)  # dá tempo da bola sumir se completou
            if achar_bola_cinza(tela.pequena()) is None:
                return
        self.log("Bola cinza ainda na tela depois de 3 rodadas.")

    def fase_isca(self, tela, isca0):
        """Minigame da barra "ISCA": laço rápido que captura SÓ a região da barra (bem mais rápido
        que a tela inteira) e aperta o E quando o marcador cruza o meio do bloco verde."""
        self.status("barra ISCA")
        self.log("Barra ISCA detectada")
        ctrl = ControladorIsca()
        f = tela.fator
        tx0, tx1 = isca0["trilho"]
        yc = isca0["y"]
        esc = ESCALA
        left = max(0, int(tx0 / esc - 160 * f))
        right = min(tela.box["width"], int(tx1 / esc + 160 * f))
        top = max(0, int(yc / esc - 90 * f))
        alt = min(tela.box["height"] - top, int(180 * f))
        t_visto = time.perf_counter()
        n_apertos = 0
        cap_t = 0.01  # tempo médio de captura+detecção (entra na previsão)
        quadros, t_fps = 0, time.perf_counter()
        while True:
            self.checar()
            t0 = time.perf_counter()
            rgb = tela.regiao(left, top, right - left, alt)
            isca = achar_isca(rgb, f)
            t1 = time.perf_counter()
            cap_t = 0.8 * cap_t + 0.2 * (t1 - t0)
            quadros += 1
            if isca is not None:
                t_visto = t1
                atraso = self.cfg["isca"] + cap_t * 0.5
                if ctrl.atualizar(isca, t1, atraso):
                    entrada.keyDown("e")
                    time.sleep(0.012)
                    entrada.keyUp("e")
                    n_apertos += 1
                    m = isca["marcador"]
                    self.log(f"ISCA: aperto {n_apertos} (marcador {m:.0f}, bloco "
                             f"{isca['bloco'][0]}-{isca['bloco'][1]})")
            elif t1 - t_visto > 0.5:   # o piscar do acerto dura ~0.25 s; 0.5 s sem barra = acabou
                break
            time.sleep(0.001)
        self.log(f"Barra ISCA terminou ({n_apertos} apertos, ~{quadros / max(0.01, t1 - t_fps):.0f} fps)")
        return n_apertos

    # ---------- várias bolas verdes ao mesmo tempo ----------
    @staticmethod
    def _atualizar_rastreio(rastreio, cands, agora):
        """Acompanha cada anel no tempo: quem apareceu primeiro é o mais antigo da fila."""
        for r in rastreio:
            r["visto"] = False
        for c in cands:
            alvo = None
            for r in rastreio:
                if not r["visto"] and math.hypot(c["centro"][0] - r["c"][0],
                                                 c["centro"][1] - r["c"][1]) < 0.5 * max(c["raio"], r["R"]):
                    alvo = r
                    break
            if alvo is None:
                alvo = {"t_primeira": agora, "hist": [], "bloq": 0.0}
                rastreio.append(alvo)
            alvo.update(c=c["centro"], R=c["raio"], fill=c["fill"], visto=True, t_ultima=agora, bola=c)
            alvo["hist"] = (alvo["hist"] + [c["raio"]])[-4:]
        rastreio[:] = [r for r in rastreio if agora - r["t_ultima"] < 0.35]

    @staticmethod
    def _estavel(r, agora):
        """Anel que já parou de crescer (o raio não muda >4% nos últimos 3 quadros)."""
        h = r["hist"]
        return (len(h) >= 3 and (max(h[-3:]) - min(h[-3:])) <= 0.04 * max(h[-3:])
                and agora - r["t_primeira"] >= 0.12 and r["fill"] < 0.2)

    @staticmethod
    def _escolher_ativa(rastreio, agora):
        """As bolas ativam em FILA: a mais antiga primeiro (medido no vídeo). Espera a mais antiga
        estabilizar em vez de pular para outra; se ela não encher, o laço a bloqueia e tenta a próxima."""
        livres = [r for r in rastreio if agora >= r["bloq"]]
        if not livres:
            return None
        t0 = min(r["t_primeira"] for r in livres)
        r = max((x for x in livres if x["t_primeira"] - t0 < 0.06), key=lambda x: x["R"])
        if App._estavel(r, agora) or (agora - r["t_primeira"] > 0.7 and r["fill"] < 0.2):
            return r
        return None

    @staticmethod
    def _velocidade(hist):
        """Velocidade (fração/s) com que o disco enche, pelas últimas amostras."""
        if len(hist) < 3:
            return 0.0
        dt = hist[-1][0] - hist[0][0]
        if dt <= 0:
            return 0.0
        v = (hist[-1][1] - hist[0][1]) / dt
        return min(max(v, 0.0), 3.0)

    def segurar_bola(self, tela, b, n, n_aneis=1):
        """Segura o E na bola ativa e solta no instante exato.

        Depois do keyDown, lê só a região da bola (centenas de leituras/s), ajusta a reta de
        enchimento, calcula quando o disco encosta no anel e AGENDA o keyUp para
        (contato + delta). Depois da soltura lê a cor do centro (flash verde =
        Perfeito, bege = Fraco), mede o atraso real e alimenta o auto-ajuste."""
        cal = self.cal
        cx, cy = b["centro"][0] / ESCALA, b["centro"][1] / ESCALA
        raio = b["raio"] / ESCALA
        leitor = LeitorBola(tela, cx, cy, raio)
        delta_b = cal.delta_alvo()
        amostras, alvo, v = [], None, 0.0
        encolheu = False
        t_keyup, resultado, t_res = None, None, None
        r_min = 1.0                                   # menor raio do anel / raio inicial (anel que encolhe atrapalha a leitura)
        cor_pre, n_r, contaminado = None, 0, False   # contaminado: a cor do centro já "parecia resultado" antes da soltura
        t_press = time.perf_counter()
        entrada.keyDown("e")
        segurando = True
        t_ant = t_press
        self.status(f"bola verde {n} (segurando E)")
        try:
            while True:
                self.checar()
                t, fill, cor = leitor.ler()
                dt = max(0.001, t - t_ant)
                t_ant = t
                amostras.append((t, fill))
                r = resultado_pela_cor(cor)

                if t_keyup is not None:                  # já soltou: espera o resultado aparecer
                    # o jogo leva >= ~20 ms para mostrar o resultado; antes disso é lixo de outra bola
                    # (flash/anel-fantasma da bola anterior passando pelo centro desta)
                    if r and not contaminado and (t - t_keyup) >= 0.018:
                        resultado, t_res = r, t
                        break
                    if t - t_keyup > (0.06 if contaminado else 0.40):
                        break
                    continue

                cor_pre = cor
                # a bola terminou sozinha antes da soltura: só vale com o disco bem cheio e visto
                # em 3 leituras seguidas (a cor do cenário/flash da bola anterior dava falso positivo)
                n_r = n_r + 1 if (r and fill >= 0.60) else 0
                if n_r >= 3:
                    resultado, t_res = r, t
                    break
                if t - t_press > 0.45 and fill < 0.06:   # o disco não enche: não era a bola ativa
                    entrada.keyUp("e")
                    segurando = False
                    return "nao_ativa"
                if t - t_press > 4.0:
                    break

                r_min = min(r_min, leitor.raio_atual / leitor.r0)
                encolhendo = leitor.raio_atual < 0.93 * leitor.r0   # anel encolhendo: a reta não vale
                encolheu = encolheu or encolhendo
                est = estimar_contato(amostras) if (fill >= 0.50 and not encolheu) else None
                if est:
                    t_c, v = est
                    alvo = t_c + (delta_b / 100.0) / v     # delta_b em % de enchimento após o contato
                agora_p = time.perf_counter()
                soltar = False
                if alvo is not None and alvo - agora_p <= 1.3 * dt + 0.002:
                    soltar = True
                elif alvo is None and fill >= (0.92 if encolheu else 0.80):  # sem reta: solta pelo nível
                    alvo, soltar = agora_p, True
                elif fill >= 0.97:
                    alvo, soltar = agora_p, True
                if soltar:
                    while True:                          # espera de precisão (até o instante-alvo)
                        resto = alvo - time.perf_counter()
                        if resto <= 0:
                            break
                        if resto > 0.004:
                            time.sleep(resto - 0.003)
                    t_keyup = time.perf_counter()
                    entrada.keyUp("e")
                    segurando = False
                    contaminado = cor_pre is not None and resultado_pela_cor(cor_pre) is not None
        finally:
            if segurando:
                entrada.keyUp("e")

        nome = {"P": "PERFEITO", "F": "FRACO"}.get(resultado, "?")
        if t_keyup is None:
            self.log(f"Bola {n}: terminou antes da soltura ({nome}) | disco {fill * 100:.0f}% | "
                     f"{(t_res - t_press) * 1000:.0f} ms segurando | {len(amostras)} leituras")
            return "fim_sozinha"
        if resultado is None:
            self.log(f"Bola {n}: soltou, mas não li o resultado" +
                     (" (cor do centro já era de resultado: bola vizinha/cenário)" if contaminado else ""))
            return "sem_resultado"
        lat = t_res - t_keyup
        est = None if encolheu else estimar_contato(amostras)
        if est:
            ms_real = (t_keyup - est[0]) * 1000.0
            delta_real = ms_real * v / 10.0               # % de enchimento após o contato (v em fração/s)
            cal.registrar(delta_real, resultado == "P", lat)
            self.log(f"Bola {n}: {nome} | soltou {delta_real:+.1f}% ({ms_real:+.0f} ms) do contato "
                     f"(alvo {delta_b:+.1f}%) | atraso {lat * 1000:.0f} ms | {v * 100:.0f}%/s | "
                     f"{len(amostras)} leituras | anel {r_min * 100:.0f}% | {n_aneis} na tela")
        else:
            self.log(f"Bola {n}: {nome} (anel encolheu: soltou por nível, não entra no auto-ajuste)")
        return resultado

    def minigame(self, tela):
        rastreio = []            # anéis acompanhados no tempo (fila)
        ignorado = None          # (cx, cy, raio, instante) da bola que acabamos de soltar
        n_bolas = 0
        ultima_atividade = time.time()
        fim_max = time.time() + 60
        t_ultima_verde = None    # última vez que uma bola verde de verdade apareceu
        cinza_ant = None         # bola cinza vista no frame anterior (confirmação)
        frames, t_fps = 0, time.time()

        while time.time() < fim_max:
            self.checar()
            small = tela.pequena()
            agora = time.time()

            frames += 1
            if agora - t_fps >= 5:
                self.log(f"laço: {frames / (agora - t_fps):.0f} fps")
                frames, t_fps = 0, agora

            # 0) minigame da barra "ISCA" (vem antes dos círculos verdes)
            isca = achar_isca(small, ESCALA * tela.fator)
            if isca is not None and isca["marcador"] is not None:
                self.fase_isca(tela, isca)
                ultima_atividade = time.time()
                continue

            verdes = achar_bolas_verdes(small)

            # tira o anel-fantasma da bola que acabou de ser solta
            cands = []
            for b in verdes:
                if (ignorado is not None and agora - ignorado[3] < IGNORAR_FANTASMA and
                        math.hypot(b["centro"][0] - ignorado[0],
                                   b["centro"][1] - ignorado[1])
                        < 0.6 * max(b["raio"], ignorado[2])):
                    continue
                cands.append(b)
            self._atualizar_rastreio(rastreio, cands, agora)
            if cands:
                t_ultima_verde = agora
                ultima_atividade = agora

            # 1) bola cinza: só existe DEPOIS das bolas verdes (aparece ~0.2 s depois da última).
            #    Exige ver a mesma bola em 2 frames seguidos.
            if (not cands and n_bolas > 0 and t_ultima_verde is not None
                    and agora - t_ultima_verde < JANELA_CINZA):
                cinza = achar_bola_cinza(small)
                if cinza is not None and cinza_ant is not None and math.hypot(
                        cinza["centro"][0] - cinza_ant["centro"][0],
                        cinza["centro"][1] - cinza_ant["centro"][1]) < 0.35 * cinza["raio"]:
                    self.log(f"Bola cinza confirmada (raio {cinza['raio']:.0f}, "
                             f"nota {cinza['pontos']:.2f})")
                    self.fase_cinza(tela)
                    return True
                cinza_ant = cinza
            else:
                cinza_ant = None

            # 2) bola verde ativa (a mais antiga da fila): segura e solta no instante exato
            ativa = self._escolher_ativa(rastreio, agora) if cands else None
            if ativa is not None:
                n_bolas += 1
                res = self.segurar_bola(tela, ativa["bola"], n_bolas, len(rastreio))
                agora = time.time()
                ultima_atividade = t_ultima_verde = agora
                if res == "nao_ativa":
                    n_bolas -= 1
                    ativa["falhas"] = ativa.get("falhas", 0) + 1
                    ativa["bloq"] = agora + 1.0 * (2 ** (ativa["falhas"] - 1))   # 1 s, 2 s, 4 s...: círculo que nunca enche = falso
                    self.log(f"Bola {n_bolas + 1}: o disco não encheu (círculo {ativa['c'][0] * 2:.0f},{ativa['c'][1] * 2:.0f}, "
                             f"{len(rastreio)} na tela) - ignorando por {ativa['bloq'] - agora:.0f} s")
                else:
                    c = ativa["c"]
                    ignorado = (c[0], c[1], ativa["R"], agora)
                    rastreio[:] = [r for r in rastreio if r is not ativa and math.hypot(
                        r["c"][0] - c[0], r["c"][1] - c[1]) >= 0.6 * ativa["R"]]
                for r in rastreio:                    # durante a soltura não olhamos a tela inteira
                    r["t_ultima"] = agora
                cinza_ant = None
                continue

            if time.time() - ultima_atividade > 18:
                return False
            time.sleep(0.002)

        return False


if __name__ == "__main__":
    root = ctk.CTk()
    App(root)
    root.mainloop()