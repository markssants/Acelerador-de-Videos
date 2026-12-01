#!/usr/bin/env python3
"""
Encurtador / Acelerador de Vídeo para macOS.

Ajusta a duração total de qualquer vídeo (acelerando ou desacelerando o vídeo
inteiro, sem cortar) para que ele caiba exatamente no tempo desejado.

Exemplos:
  ./encurtar_video.py gravacao_4h.mp4 1m
  ./encurtar_video.py aula.mov 00:02:30 --rapido
  ./encurtar_video.py video.mp4 45s --sem-audio -o resumo.mp4
  ./encurtar_video.py                  (modo interativo com janela do Finder)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

# Garante que binários do Homebrew sejam encontrados mesmo ao abrir via Finder (.command)
EXTRA_PATHS = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
for _p in EXTRA_PATHS:
    if _p not in os.environ.get("PATH", "").split(":"):
        os.environ["PATH"] = f"{_p}:{os.environ.get('PATH', '')}"

AUTO_MUTE_MAX_SPEED = 16.0
AUTO_MUTE_MIN_SPEED = 0.25


def encontrar_binario(nome: str) -> str:
    caminho = shutil.which(nome)
    if not caminho:
        print(f"\nErro: '{nome}' não encontrado neste Mac.", file=sys.stderr)
        print("Instale o FFmpeg com o Homebrew rodando no Terminal:", file=sys.stderr)
        print("  brew install ffmpeg\n", file=sys.stderr)
        sys.exit(1)
    return caminho


def parse_duracao(texto: str) -> float:
    """
    Converte formatos humanos de duração para segundos:
      - '60', '45.5'         -> segundos
      - '90s', '1m', '1m30s' -> unidades (h, m, s)
      - '1h2m3s'             -> unidades combinadas
      - '01:30', '00:01:30'  -> MM:SS ou HH:MM:SS
    """
    bruto = texto.strip().lower().replace(",", ".")
    if not bruto:
        raise ValueError("Duração vazia.")

    # Número simples (em segundos)
    if re.fullmatch(r"\d+(\.\d+)?", bruto):
        val = float(bruto)
        if val <= 0:
            raise ValueError("A duração precisa ser maior que zero.")
        return val

    # Formato HH:MM:SS ou MM:SS
    if ":" in bruto:
        partes = bruto.split(":")
        if len(partes) not in (2, 3):
            raise ValueError(f"Formato de tempo inválido: '{texto}'")
        try:
            nums = [float(p) for p in partes]
        except ValueError as exc:
            raise ValueError(f"Formato de tempo inválido: '{texto}'") from exc
        if any(n < 0 for n in nums):
            raise ValueError("A duração não pode ser negativa.")
        if len(nums) == 2:
            total = nums[0] * 60.0 + nums[1]
        else:
            total = nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
        if total <= 0:
            raise ValueError("A duração precisa ser maior que zero.")
        return total

    # Formato com unidades: 1h30m15s, 2m, 45s, 1.5m
    matches = list(re.finditer(r"(\d+(?:\.\d+)?)\s*([hms])", bruto))
    reconstruido = "".join(m.group(0) for m in matches).replace(" ", "")
    if matches and reconstruido == bruto.replace(" ", ""):
        multiplicadores = {"h": 3600.0, "m": 60.0, "s": 1.0}
        total = sum(float(m.group(1)) * multiplicadores[m.group(2)] for m in matches)
        if total <= 0:
            raise ValueError("A duração precisa ser maior que zero.")
        return total

    raise ValueError(
        f"Não entendi a duração '{texto}'. Use formatos como: 60, 45s, 1m, 1m30s, 00:01:00"
    )


def formatar_tempo(segundos: float) -> str:
    segundos = max(0.0, segundos)
    total_int = int(round(segundos))
    h, resto = divmod(total_int, 3600)
    m, s = divmod(resto, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def formatar_tag_arquivo(segundos: float) -> str:
    total_int = int(round(segundos))
    if total_int <= 0:
        return f"{segundos:.1f}s"
    h, resto = divmod(total_int, 3600)
    m, s = divmod(resto, 60)
    partes = []
    if h:
        partes.append(f"{h}h")
    if m:
        partes.append(f"{m}m")
    if s or not partes:
        partes.append(f"{s}s")
    return "".join(partes)


def limpar_caminho_terminal(entrada: str) -> str:
    """Limpa aspas e barras invertidas vindas de arrastar-e-soltar no Terminal do Mac."""
    texto = entrada.strip()
    if not texto:
        return ""
    try:
        tokens = shlex.split(texto)
        if tokens:
            return os.path.expanduser(" ".join(tokens))
    except ValueError:
        pass
    return os.path.expanduser(texto.strip("'\""))


def escolher_arquivo_mac() -> Optional[str]:
    """Abre a janela nativa do Finder no macOS para o usuário escolher um vídeo."""
    script = (
        'POSIX path of (choose file with prompt "Escolha o vídeo que deseja acelerar:" '
        'of type {"public.movie"})'
    )
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip() or None
    except subprocess.CalledProcessError:
        return None


def inspecionar_video(ffprobe: str, caminho: Path) -> dict:
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,r_frame_rate,avg_frame_rate,duration",
        "-of",
        "json",
        str(caminho),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Falha ao ler informações do vídeo:\n{res.stderr.strip()}")

    dados = json.loads(res.stdout)
    streams = dados.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not video_stream:
        raise RuntimeError("O arquivo informado não contém nenhuma trilha de vídeo.")

    # Duração: tenta format.duration, depois stream de vídeo
    dur_str = dados.get("format", {}).get("duration") or video_stream.get("duration")
    if not dur_str or dur_str == "N/A":
        raise RuntimeError("Não foi possível determinar a duração do vídeo.")
    duracao = float(dur_str)
    if duracao <= 0:
        raise RuntimeError("A duração do vídeo é inválida (0s).")

    # FPS original
    fps = 30.0
    for chave in ("avg_frame_rate", "r_frame_rate"):
        raw = video_stream.get(chave, "")
        if raw and raw != "0/0" and "/" in raw:
            num, den = raw.split("/", 1)
            try:
                val = float(num) / float(den)
                if 1.0 <= val <= 240.0:
                    fps = val
                    break
            except (ValueError, ZeroDivisionError):
                pass

    return {
        "duracao": duracao,
        "largura": int(video_stream.get("width", 0)),
        "altura": int(video_stream.get("height", 0)),
        "fps": fps,
        "tem_audio": audio_stream is not None,
    }


def construir_cadeia_atempo(velocidade: float) -> str:
    """
    Constrói uma cadeia segura de filtros atempo (cada estágio entre 0.5 e 2.0)
    para compatibilidade máxima e preservação de tom.
    """
    filtros = ["asetpts=PTS-STARTPTS"]
    restante = velocidade
    while restante > 2.0:
        filtros.append("atempo=2.0")
        restante /= 2.0
    while restante < 0.5:
        filtros.append("atempo=0.5")
        restante /= 0.5
    filtros.append(f"atempo={restante:.6f}")
    return ",".join(filtros)


def gerar_caminho_saida(entrada: Path, duracao_alvo: float, saida_arg: Optional[str]) -> Path:
    if saida_arg:
        return Path(os.path.expanduser(saida_arg)).resolve()

    tag = formatar_tag_arquivo(duracao_alvo)
    base = entrada.parent / f"{entrada.stem}_{tag}.mp4"
    if not base.exists():
        return base

    contador = 2
    while True:
        candidato = entrada.parent / f"{entrada.stem}_{tag}_{contador}.mp4"
        if not candidato.exists():
            return candidato
        contador += 1


def desenhar_progresso(
    atual_s: float, alvo_s: float, inicio_wall: float, finalizado: bool = False
) -> None:
    pct = 1.0 if finalizado else min(0.999, max(0.0, atual_s / max(alvo_s, 0.001)))
    largura_barra = 28
    preenchido = int(round(pct * largura_barra))
    barra = "█" * preenchido + "░" * (largura_barra - preenchido)

    decorrido = time.monotonic() - inicio_wall
    if finalizado:
        eta_str = f"Concluído em {formatar_tempo(decorrido)}"
    elif pct > 0.01:
        eta = decorrido * (1.0 - pct) / pct
        eta_str = f"Restante: ~{formatar_tempo(eta)}"
    else:
        eta_str = "Calculando..."

    linha = (
        f"\r  [{barra}] {pct * 100:5.1f}% | "
        f"{formatar_tempo(min(atual_s, alvo_s))} / {formatar_tempo(alvo_s)} | {eta_str}   "
    )
    sys.stdout.write(linha)
    sys.stdout.flush()


def executar_ffmpeg(
    ffmpeg: str,
    entrada: Path,
    saida: Path,
    info: dict,
    duracao_alvo: float,
    fps_saida: float,
    manter_audio: bool,
    modo_rapido: bool,
    usar_gpu: bool,
    qualidade_vt: int,
    crf_cpu: int,
) -> tuple[bool, str]:
    duracao_orig = info["duracao"]
    fator_pts = duracao_alvo / duracao_orig
    velocidade = duracao_orig / duracao_alvo

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]

    if usar_gpu:
        cmd += ["-hwaccel", "videotoolbox"]

    if modo_rapido:
        # Decodifica apenas keyframes: absurdamente mais rápido para vídeos de várias horas
        cmd += ["-skip_frame", "nokey"]

    cmd += ["-i", str(entrada)]

    # Filtro de vídeo: ajusta timestamps desde 0, fixa FPS de saída e garante dimensões pares
    vf_partes = [
        f"setpts=(PTS-STARTPTS)*{fator_pts:.10f}",
        f"fps={fps_saida:.3f}",
    ]
    if info["largura"] % 2 != 0 or info["altura"] % 2 != 0:
        vf_partes.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")

    cmd += ["-map", "0:v:0", "-vf", ",".join(vf_partes)]

    # Áudio
    if manter_audio and info["tem_audio"] and not modo_rapido:
        cmd += [
            "-map",
            "0:a:0",
            "-af",
            construir_cadeia_atempo(velocidade),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ]
    else:
        cmd += ["-an"]

    # Codec de vídeo (compatível com QuickTime, Finder, iPhone, WhatsApp)
    if usar_gpu:
        cmd += [
            "-c:v",
            "h264_videotoolbox",
            "-q:v",
            str(qualidade_vt),
            "-allow_sw",
            "1",
            "-pix_fmt",
            "yuv420p",
        ]
    else:
        cmd += [
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            str(crf_cpu),
            "-pix_fmt",
            "yuv420p",
        ]

    cmd += [
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(saida),
    ]

    inicio_wall = time.monotonic()
    stderr_linhas: list[str] = []

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    try:
        assert proc.stdout is not None
        for linha in proc.stdout:
            linha = linha.strip()
            if linha.startswith("out_time_us="):
                val = linha.split("=", 1)[1]
                if val.lstrip("-").isdigit():
                    atual_s = max(0.0, int(val) / 1_000_000.0)
                    desenhar_progresso(atual_s, duracao_alvo, inicio_wall)
            elif linha == "progress=end":
                desenhar_progresso(duracao_alvo, duracao_alvo, inicio_wall, finalizado=True)
    except KeyboardInterrupt:
        proc.terminate()
        proc.wait()
        if saida.exists():
            saida.unlink(missing_ok=True)
        print("\n\nOperação cancelada pelo usuário.")
        sys.exit(130)

    assert proc.stderr is not None
    stderr_texto = proc.stderr.read().strip()
    if stderr_texto:
        stderr_linhas.append(stderr_texto)

    rc = proc.wait()
    if rc == 0:
        desenhar_progresso(duracao_alvo, duracao_alvo, inicio_wall, finalizado=True)
        print()
        return True, ""

    print()
    return False, "\n".join(stderr_linhas)


def modo_interativo() -> argparse.Namespace:
    print("\n============================================")
    print("  Encurtador / Acelerador de Vídeo (macOS)")
    print("============================================\n")

    entrada_str = ""
    if sys.platform == "darwin":
        resp = input("Pressione ENTER para escolher o vídeo no Finder (ou arraste o arquivo aqui): ").strip()
        if resp:
            entrada_str = limpar_caminho_terminal(resp)
        else:
            escolhido = escolher_arquivo_mac()
            if not escolhido:
                print("Nenhum arquivo selecionado. Saindo.")
                sys.exit(0)
            entrada_str = escolhido
    else:
        entrada_str = limpar_caminho_terminal(input("Caminho do vídeo: "))

    caminho = Path(entrada_str)
    if not caminho.is_file():
        print(f"Erro: arquivo não encontrado: {caminho}", file=sys.stderr)
        sys.exit(1)

    ffprobe = encontrar_binario("ffprobe")
    info = inspecionar_video(ffprobe, caminho)
    print(f"\nVídeo selecionado: {caminho.name}")
    print(
        f"Duração atual:     {formatar_tempo(info['duracao'])} "
        f"({info['largura']}x{info['altura']} @ {info['fps']:.2f} fps)"
    )

    while True:
        dur_str = input(
            "\nQual a duração final desejada? (ex: 1m, 30s, 1m30s, 00:01:00): "
        ).strip()
        try:
            duracao_alvo = parse_duracao(dur_str)
            break
        except ValueError as e:
            print(f"  {e}")

    velocidade = info["duracao"] / duracao_alvo
    rapido = False
    if velocidade >= 30.0:
        print(
            f"\nEsse vídeo será acelerado em {velocidade:.1f}x! "
            "Para vídeos muito longos (como 4 horas -> 1 minuto), o Modo Rápido"
        )
        print(
            "lê apenas os quadros-chave (keyframes) e termina dezenas de vezes mais rápido."
        )
        resp_rapido = input("Usar Modo Rápido? [S/n]: ").strip().lower()
        rapido = resp_rapido in ("", "s", "sim", "y", "yes")

    return argparse.Namespace(
        video=str(caminho),
        duracao=dur_str,
        saida=None,
        fps=None,
        rapido=rapido,
        sem_audio=False,
        com_audio=False,
        cpu=False,
        qualidade=65,
        crf=20,
        revelar=True,
    )


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Acelera (ou desacelera) um vídeo inteiro para que ele fique exatamente "
            "com a duração desejada, sem cortar nenhuma parte."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemplos:\n"
            "  ./encurtar_video.py video_4h.mp4 1m\n"
            "  ./encurtar_video.py video_4h.mp4 1m --rapido\n"
            "  ./encurtar_video.py aula.mov 00:02:30 --fps 30\n"
            "  ./encurtar_video.py clipe.mp4 45s --sem-audio -o pronto.mp4\n"
            "  ./encurtar_video.py                      (abre modo interativo)\n"
        ),
    )
    parser.add_argument("video", nargs="?", help="Caminho do arquivo de vídeo de entrada")
    parser.add_argument(
        "duracao",
        nargs="?",
        help="Duração final desejada (ex: 60, 45s, 1m, 1m30s, 00:01:00)",
    )
    parser.add_argument("-o", "--saida", help="Caminho do arquivo .mp4 de saída")
    parser.add_argument(
        "--fps",
        type=float,
        help="FPS do vídeo final (padrão: mantém o original, limitado a 60 fps)",
    )
    parser.add_argument(
        "--rapido",
        action="store_true",
        help=(
            "Modo turbo para vídeos muito longos (ex: 4h -> 1m): lê só keyframes "
            "(muito mais rápido; remove o áudio automaticamente)."
        ),
    )
    grupo_audio = parser.add_mutually_exclusive_group()
    grupo_audio.add_argument(
        "--sem-audio", action="store_true", help="Remove o áudio do vídeo final"
    )
    grupo_audio.add_argument(
        "--com-audio",
        action="store_true",
        help="Força manter e acelerar o áudio mesmo em velocidades extremas (>16x)",
    )
    parser.add_argument(
        "--cpu",
        action="store_true",
        help="Força codificação por CPU (libx264) em vez da GPU do Mac (VideoToolbox)",
    )
    parser.add_argument(
        "--qualidade",
        type=int,
        default=65,
        help="Qualidade para GPU VideoToolbox de 1 a 100 (padrão: 65)",
    )
    parser.add_argument(
        "--crf",
        type=int,
        default=20,
        help="Qualidade CRF para CPU libx264 (menor = melhor, padrão: 20)",
    )
    parser.add_argument(
        "--revelar",
        action="store_true",
        help="Mostra o vídeo pronto no Finder ao terminar",
    )
    return parser


def main() -> None:
    parser = criar_parser()
    args = parser.parse_args()

    if not args.video and not args.duracao:
        args = modo_interativo()
    elif not args.video or not args.duracao:
        parser.error("Informe o vídeo e a duração final (ou rode sem argumentos para o modo interativo).")

    ffmpeg = encontrar_binario("ffmpeg")
    ffprobe = encontrar_binario("ffprobe")

    entrada = Path(limpar_caminho_terminal(args.video)).resolve()
    if not entrada.is_file():
        print(f"Erro: arquivo não encontrado: {entrada}", file=sys.stderr)
        sys.exit(1)

    try:
        duracao_alvo = parse_duracao(args.duracao)
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        sys.exit(1)

    info = inspecionar_video(ffprobe, entrada)
    duracao_orig = info["duracao"]
    velocidade = duracao_orig / duracao_alvo

    if args.fps is not None:
        if args.fps <= 0 or args.fps > 240:
            print("Erro: --fps deve estar entre 1 e 240.", file=sys.stderr)
            sys.exit(1)
        fps_saida = args.fps
    else:
        fps_saida = min(info["fps"], 60.0)

    # Decide política de áudio
    motivo_audio = ""
    if not info["tem_audio"]:
        manter_audio = False
        motivo_audio = "vídeo original sem áudio"
    elif args.sem_audio:
        manter_audio = False
        motivo_audio = "removido via --sem-audio"
    elif args.rapido:
        manter_audio = False
        motivo_audio = "removido no --rapido (timelapse)"
    elif args.com_audio:
        manter_audio = True
        motivo_audio = f"acelerado {velocidade:.2f}x"
    elif velocidade > AUTO_MUTE_MAX_SPEED or velocidade < AUTO_MUTE_MIN_SPEED:
        manter_audio = False
        motivo_audio = (
            f"removido automaticamente (em {velocidade:.1f}x o áudio fica distorcido; "
            "use --com-audio se quiser manter)"
        )
    else:
        manter_audio = True
        motivo_audio = f"ajustado para {velocidade:.2f}x"

    saida = gerar_caminho_saida(entrada, duracao_alvo, args.saida)
    saida.parent.mkdir(parents=True, exist_ok=True)

    acao = "Aceleração" if velocidade >= 1.0 else "Desaceleração"
    usar_gpu = (not args.cpu) and (sys.platform == "darwin")

    print("\n--- Resumo do Processamento ---")
    print(f"  Entrada:     {entrada}")
    print(f"  Saída:       {saida}")
    print(f"  Duração:     {formatar_tempo(duracao_orig)} -> {formatar_tempo(duracao_alvo)}")
    print(f"  {acao}:  {velocidade:.2f}x")
    print(f"  Vídeo:       {info['largura']}x{info['altura']} @ {fps_saida:.2f} fps")
    print(f"  Áudio:       {motivo_audio}")
    print(f"  Motor:       {'GPU Mac (VideoToolbox)' if usar_gpu else 'CPU (libx264)'}"
          + (" + Modo Rápido (keyframes)" if args.rapido else ""))
    print("-------------------------------\n")

    if velocidade >= 30.0 and not args.rapido:
        print(
            "  Dica: para acelerar vídeos muito longos ainda mais rápido, "
            "você pode usar a opção --rapido.\n"
        )

    ok, erro = executar_ffmpeg(
        ffmpeg=ffmpeg,
        entrada=entrada,
        saida=saida,
        info=info,
        duracao_alvo=duracao_alvo,
        fps_saida=fps_saida,
        manter_audio=manter_audio,
        modo_rapido=args.rapido,
        usar_gpu=usar_gpu,
        qualidade_vt=args.qualidade,
        crf_cpu=args.crf,
    )

    # Fallback automático para CPU (libx264) caso VideoToolbox falhe com algum codec/formato exótico
    if not ok and usar_gpu:
        print("  Aviso: GPU VideoToolbox não conseguiu processar este formato. Tentando com CPU (libx264)...")
        ok, erro = executar_ffmpeg(
            ffmpeg=ffmpeg,
            entrada=entrada,
            saida=saida,
            info=info,
            duracao_alvo=duracao_alvo,
            fps_saida=fps_saida,
            manter_audio=manter_audio,
            modo_rapido=args.rapido,
            usar_gpu=False,
            qualidade_vt=args.qualidade,
            crf_cpu=args.crf,
        )

    if not ok:
        if saida.exists():
            saida.unlink(missing_ok=True)
        print(f"\nErro ao processar o vídeo:\n{erro}", file=sys.stderr)
        sys.exit(1)

    # Confirma duração final real
    try:
        info_final = inspecionar_video(ffprobe, saida)
        dur_final_str = formatar_tempo(info_final["duracao"])
    except Exception:
        dur_final_str = formatar_tempo(duracao_alvo)

    tamanho_mb = saida.stat().st_size / (1024 * 1024)
    print(f"\nPronto! Vídeo salvo em:\n  {saida}")
    print(f"  Duração final: {dur_final_str} | Tamanho: {tamanho_mb:.2f} MB\n")

    if args.revelar and sys.platform == "darwin":
        subprocess.run(["open", "-R", str(saida)], check=False)


if __name__ == "__main__":
    main()
