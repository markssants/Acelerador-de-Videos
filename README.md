# Encurtador / Acelerador de Vídeo para macOS

Script para Mac que acelera (ou desacelera) um vídeo **inteiro** para que ele fique exatamente com a duração desejada — sem cortar nenhuma parte.

Exemplo: transformar uma gravação de **4 horas** em um timelapse contínuo de **1 minuto** (240x mais rápido).

## Pré-requisitos

- macOS com `python3` e `ffmpeg` instalados (neste Mac ambos já estão instalados via Homebrew).
- Se usar em outro Mac sem FFmpeg: `brew install ffmpeg`

## Como usar

### 1. Pelo Finder (mais fácil)
Dê **duplo clique** em `Encurtar Video.command`:
1. Pressione `ENTER` para escolher o vídeo na janela do Finder (ou arraste o arquivo para o Terminal).
2. Digite a duração final desejada (ex: `1m`, `45s`, `1m30s`, `00:01:00`).
3. Para acelerações muito grandes (30x ou mais), escolha se quer o **Modo Rápido**.
4. Ao finalizar, o vídeo pronto (`.mp4`) é salvo na mesma pasta e exibido no Finder.

### 2. Pelo Terminal
```bash
# Vídeo de 4 horas -> 1 minuto (modo normal, lê todos os quadros)
./encurtar_video.py gravacao_4h.mp4 1m

# Vídeo de 4 horas -> 1 minuto (modo rápido: lê apenas keyframes, muito mais rápido)
./encurtar_video.py gravacao_4h.mp4 1m --rapido

# Outros formatos de duração aceitos
./encurtar_video.py aula.mov 90
./encurtar_video.py aula.mov 1m30s
./encurtar_video.py aula.mov 00:01:30

# Opções extras
./encurtar_video.py video.mp4 30s --sem-audio --fps 30 -o resumo.mp4
./encurtar_video.py video.mp4 1m --com-audio   # força manter áudio mesmo >16x
./encurtar_video.py video.mp4 1m --cpu         # usa libx264 em vez da GPU VideoToolbox
```

## O que o script faz automaticamente

- **Aceleração por hardware do Mac (`VideoToolbox`)**, com fallback automático para CPU (`libx264`).
- **Compatibilidade garantida** com QuickTime, Finder, iPhone e WhatsApp (`H.264 + yuv420p + faststart`).
- **Áudio inteligente**: mantém e ajusta a velocidade do áudio até 16x; acima disso (como 4h → 1m = 240x), remove o áudio automaticamente para evitar ruído distorcido (use `--com-audio` se quiser forçar manter).
- **Modo `--rapido`**: ideal para vídeos de várias horas virarem 1 minuto — lê apenas os quadros-chave (*keyframes*), reduzindo o tempo de processamento em dezenas de vezes.
- **Nunca sobrescreve** o vídeo original.
