"""Mede a ida e volta entre o loopback WASAPI do FxSound e o microfone do Basike."""
from contextlib import ExitStack
import time

import numpy as np
import pyaudiowpatch as pa


RATE = 48000
BLOCK = 480


def sinais():
    rng = np.random.default_rng(317)
    t = np.arange(4320) / RATE
    saida = np.zeros(RATE * 10, dtype='<i2')
    pulsos = []
    for i in range(7):
        frequencias = rng.uniform(700, 3100, 10)
        hz = np.interp(t, np.linspace(0, t[-1], len(frequencias)), frequencias)
        onda = np.sin(np.cumsum(hz) * (2 * np.pi / RATE)) * np.hanning(len(t))
        pos = int((1.1 + i * 1.14) * RATE)
        saida[pos:pos+len(t)] = np.round(3200 * onda)
        pulsos.append((pos, onda))
    return np.repeat(saida, 2).tobytes(), pulsos


class Captura:
    def __init__(self):
        self.blocos = []

    def callback(self, data, n, info, flags):
        agora = time.perf_counter()
        # Os dois dispositivos têm o mesmo relógio de referência no processo.
        # Transfere o instante estimado da primeira amostra de cada bloco para esse relógio.
        atraso = info['current_time'] - info['input_buffer_adc_time']
        valido = 0 <= atraso < .3 and info['input_buffer_adc_time'] > 0
        inicio = agora - (atraso if valido else n / RATE)
        self.blocos.append((inicio, np.frombuffer(data, '<i2')[::2].copy(), valido, flags))
        return None, pa.paContinue

    def preparar(self):
        if not self.blocos:
            raise RuntimeError('Endpoint sem amostras')
        dados = np.concatenate([b[1] for b in self.blocos]).astype(np.float64)
        tamanhos = np.array([len(b[1]) for b in self.blocos])
        pos = np.cumsum(tamanhos) - tamanhos
        instantes = np.array([b[0] for b in self.blocos])
        return dados, instantes, pos


def instante_pulso(captura, onda, inicio, fim):
    dados, tempos, offsets = captura
    blocos = np.flatnonzero((tempos >= inicio - .015) & (tempos <= fim + .11))
    if not len(blocos):
        return None
    offset = offsets[blocos[0]]
    amostra = dados[offset:offsets[blocos[-1]]]
    if len(amostra) <= len(onda):
        return None
    # Correlação normalizada em janelas de 90 ms, com rejeição de componente contínua.
    n = len(onda)
    molde = onda - np.mean(onda)
    tam = 1 << (len(amostra) + n - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(amostra, tam) * np.fft.rfft(molde[::-1], tam), tam)
    corr = np.abs(corr[n-1:len(amostra)])
    soma = np.r_[0., np.cumsum(amostra)]
    sq = np.r_[0., np.cumsum(amostra*amostra)]
    energia = sq[n:] - sq[:-n] - (soma[n:]-soma[:-n])**2/n
    score = corr / np.sqrt(np.maximum(energia, n) * np.dot(molde, molde))
    p = int(np.argmax(score))
    melhor = float(score[p])
    score[max(0,p-768):p+769] = 0
    if melhor < .10 or melhor < 1.45 * score.max():
        return None
    pos = offset + p
    b = np.searchsorted(offsets, pos, side='right') - 1
    return tempos[b] + (pos - offsets[b]) / RATE, melhor


def main():
    pcm, pulsos = sinais()
    ref, mic = Captura(), Captura()
    with pa.PyAudio() as audio, ExitStack() as streams:
        host = audio.get_host_api_info_by_type(pa.paWASAPI)
        saida = audio.get_device_info_by_index(host['defaultOutputDevice'])
        entrada = audio.get_device_info_by_index(host['defaultInputDevice'])
        if 'fxsound' not in saida['name'].lower() or 'cable output' not in entrada['name'].lower():
            raise RuntimeError('A medição precisa de FxSound e CABLE Output como dispositivos padrão.')
        espelho = audio.get_wasapi_loopback_analogue_by_dict(saida)
        for dev, cap in ((espelho, ref), (entrada, mic)):
            streams.enter_context(audio.open(rate=RATE,channels=2,format=pa.paInt16,input=True,
                            input_device_index=dev['index'],frames_per_buffer=BLOCK,stream_callback=cap.callback))
        player = streams.enter_context(audio.open(rate=RATE,channels=2,format=pa.paInt16,output=True,
                            output_device_index=saida['index'],frames_per_buffer=BLOCK))
        inicio = time.perf_counter()
        player.write(pcm)
        time.sleep(.35)
    a, b = ref.preparar(), mic.preparar()
    print('Blocos com tempo ADC válido (referência, microfone):',
          *(sum(x[2] for x in c.blocos)/len(c.blocos) for c in (ref,mic)))
    atrasos = []
    for i,(pos,onda) in enumerate(pulsos,1):
        previsto = inicio + pos/RATE
        r = instante_pulso(a, onda, previsto-.20, previsto+.28)
        m = instante_pulso(b, onda, r[0]+.005, r[0]+.95) if r else None
        if r and m:
            ms = (m[0] - r[0]) * 1000
            print(f'{i}: {ms:.1f} ms (correlação referência={r[1]:.2f}, microfone={m[1]:.2f})')
            atrasos.append(ms)
        else:
            print(f'{i}: sem correspondência inequívoca, referência={bool(r)}')
    if len(atrasos) < 4:
        raise SystemExit('Pulsos insuficientes para estimar a latência acústica.')
    print(f'{len(atrasos)}/7 pulsos, mediana {np.median(atrasos):.1f} ms, faixa {min(atrasos):.1f}–{max(atrasos):.1f} ms.')


if __name__ == '__main__':
    main()
