"""Toca dois tons baixos e procura interrupções antes e depois do FxSound."""
import argparse
from contextlib import ExitStack
import time

import numpy as np
import pyaudiowpatch as pa

from audio_basike import dispositivos, selecionar


RATE = 48000


def contar_eventos(indices, intervalo):
    if not len(indices):
        return 0
    return 1 + int(np.count_nonzero(np.diff(indices) > intervalo))


def analisar(captura, segundos, frequencias):
    if not captura:
        return 'sem amostras'
    audio = np.frombuffer(b''.join(captura), '<i2').reshape(-1, 2)
    # Centraliza a janela para excluir os fades e a abertura e fechamento do WASAPI.
    tamanho = (segundos - 3) * RATE
    if len(audio) < tamanho:
        return 'captura curta demais'
    inicio = (len(audio) - tamanho) // 2
    partes = []
    for i, freq in enumerate(frequencias):
        x = audio[inicio:inicio + tamanho, i].astype(float)
        omega = 2 * np.pi * freq / RATE
        n = 2400 if freq < 100 else 240  # Ao menos três ciclos para estimar a amplitude.
        t = omega * np.arange(n)
        base = np.stack((np.sin(t), np.cos(t), np.ones(n)), axis=1)
        blocos = x.reshape(-1, n)
        coef = blocos @ np.linalg.pinv(base).T
        amplitudes = np.hypot(coef[:, 0], coef[:, 1])
        nivel = np.median(amplitudes)
        if nivel < 8:
            partes.append('tom ausente')
            continue
        erro = blocos - coef @ base.T
        fundo = np.median(np.sqrt(np.mean(erro**2, axis=1))) / nivel
        # Uma senoide contínua satisfaz esta recorrência em cada amostra.
        residuo = np.abs(x[2:] - 2 * np.cos(omega) * x[1:-1] + x[:-2])
        limiar = max(nivel * .15, 8 * np.quantile(residuo, .95), 8)
        impulsos = np.flatnonzero(residuo > limiar)
        quedas = np.flatnonzero(amplitudes < nivel / 2)
        partes.append(f'{contar_eventos(impulsos, 960)} impulsos, '
                      f'{contar_eventos(quedas, max(1, 960 // n))} quedas, fundo/tom={fundo:.2f}, '
                      f'pico={20*np.log10(max(1,np.max(np.abs(x)))/32768):.1f} dBFS, '
                      f'{np.count_nonzero(np.abs(x) >= 32767)} amostras no limite')
    return ' | '.join(partes)


def testar(segundos, frequencias, nivel_db):
    t = np.arange(RATE * segundos) / RATE
    env = np.minimum(1, np.minimum(t, segundos - t) * 10)
    pcm = np.column_stack([32767 * 10**(nivel_db / 20) * env * np.sin(2 * np.pi * f * t) for f in frequencias])
    with ExitStack() as stack:
        a = stack.enter_context(pa.PyAudio())
        devs = dispositivos(a)
        gravacoes = []
        for nome in ('FxSound', 'Steam Streaming Speakers'):
            dev = selecionar(devs, nome, True)
            dados = []
            flags = []
            def receber(data, n, info, status, dados=dados, flags=flags):
                dados.append(data)
                if status:
                    flags.append(status)
                return None, pa.paContinue
            stack.enter_context(a.open(rate=RATE, channels=2, format=pa.paInt16,
                input=True, input_device_index=dev['index'], frames_per_buffer=480,
                stream_callback=receber))
            gravacoes.append((nome, dados, flags))
        dev = selecionar(devs, 'FxSound', False)
        out = stack.enter_context(a.open(rate=RATE, channels=2, format=pa.paInt16,
            output=True, output_device_index=dev['index']))
        out.write(pcm.astype('<i2').tobytes())
        time.sleep(.25)
    for nome, dados, flags in gravacoes:
        print(f'{nome}, {segundos-3}s, E | D: {analisar(dados, segundos, frequencias)}. '
              f'Avisos de captura: {len(flags)}.')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--segundos', type=int, choices=range(8, 121), default=25, metavar='8..120')
    p.add_argument('--graves', action='store_true', help='usa 67 e 89 Hz')
    p.add_argument('--nivel-db', type=int, choices=range(-48, -17), default=-36, metavar='-48..-18')
    args = p.parse_args()
    testar(args.segundos, (67, 89) if args.graves else (733, 1091), args.nivel_db)
