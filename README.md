# PB Macro

Macro de pesca para o Pixel Blade (Roblox). Faz o lançamento, a barra ISCA, as bolas verdes
(várias ao mesmo tempo) e a bola cinza, olhando apenas para a tela.

## Instalar e rodar

**Windows**

```bat
pip install -r requirements.txt
python MacroPIXELBLADE\MacroPIXELBLADE.py
```

**Linux** (X11 com o Roblox pelo [Sober](https://sober.vinegarhq.org/); Wayland não é suportado)

```sh
./rodar.sh
```

## Usar

1. Abra o jogo e pare no lugar de pesca.
2. Aperte **F6** para ligar ou desligar.

O macro só age com o Roblox em foco. Ao trocar de janela ele solta a tecla e o mouse e espera.

## Problemas

- **F8** salva a tela atual, com e sem as detecções marcadas. O mesmo acontece quando o tempo esgota.
- `macro.log` registra cada bola, a barra ISCA e os erros.
- Tudo fica em `%APPDATA%\PBMacro` (Windows) ou `~/.config/PBMacro` (Linux). As imagens são da
  tela inteira: confira antes de enviar a alguém.
- Para recomeçar o ajuste do ponto de soltura, apague `calibracao.json` dessa pasta.

## Gerar o .exe (Windows)

```bat
pip install pyinstaller
pyinstaller --onefile --noconsole --collect-all customtkinter -n PescaMacro MacroPIXELBLADE\MacroPIXELBLADE.py
```

> Usar macros pode ir contra as regras do Roblox ou do jogo. O risco é de quem usa.
