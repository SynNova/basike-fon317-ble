"""Ponte de áudio BLE do Basike para dispositivos WASAPI de 48 kHz no Windows."""
import argparse
import asyncio
import array
import ctypes
import struct
from collections import deque
from contextlib import ExitStack
import threading
import time

import av
from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError
import pyaudiowpatch as pa
from winrt.runtime import ApartmentType, init_apartment, uninit_apartment

from ble_probe import MIC_AE02, e_o_fone


SAIDA_AE01 = '0000ae01-0000-1000-8000-00805f9b34fb'
ESTADO_AE11 = '0000ae11-0000-1000-8000-00805f9b34fb'


def dispositivos(audio):
    wasapi = audio.get_host_api_info_by_type(pa.paWASAPI)['index']
    return [d for d in audio.get_device_info_generator() if d['hostApi'] == wasapi]


def selecionar(devs, nome, loopback):
    encontrados = [d for d in devs if bool(d['isLoopbackDevice']) == loopback
                   and (loopback or d['maxOutputChannels'] >= 2)
                   and nome.casefold() in d['name'].casefold()]
    if len(encontrados) != 1:
        raise ValueError(f'Dispositivo ambíguo ou ausente: {nome}. Consulte --listar.')
    d = encontrados[0]
    canais = d['maxInputChannels'] if loopback else d['maxOutputChannels']
    if canais != 2 or d['defaultSampleRate'] != 48000:
        raise ValueError(f'Configure {d["name"]} para estéreo, 48000 Hz no Windows.')
    return d


class Microfone:
    def __init__(self):
        self.decoder = av.CodecContext.create('sbc', 'r')
        self.decoder.sample_rate = 48000
        self.decoder.layout = 'mono'
        self.decoder.open()
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.sequencia = None
        self.pacotes = self.saltos = self.invalidos = 0
        self.pico = self.pares_entregues = 0

    def receber(self, _, pacote):
        if len(pacote) < 10:
            self.invalidos += 1
            return
        carga = pacote[10 + (pacote[1] & 7):]
        seq = pacote[0]
        if self.sequencia == seq:
            return
        if not carga or len(carga) % 38 or any(carga[i:i+3] != b'\x9c\xf1\x0f' for i in range(0,len(carga),38)):
            self.invalidos += 1
            return
        if self.sequencia is not None and (self.sequencia + 1) % 256 != seq:
            self.saltos += 1
        self.sequencia = seq
        mono = array.array('h')
        try:
            for i in range(0, len(carga), 38):
                for f in self.decoder.decode(av.Packet(bytes(carga[i:i+38]))):
                    mono.frombytes(bytes(f.planes[0])[:f.samples * 2])
        except av.error.FFmpegError:
            self.invalidos += 1
            return
        self.pacotes += 1
        self.pico = max(self.pico, max(map(abs, mono), default=0))
        stereo = array.array('h', [0]) * (2 * len(mono))
        stereo[0::2] = stereo[1::2] = mono
        with self.lock:
            self.buffer.extend(stereo.tobytes())
            if len(self.buffer) > 48000 * 4 // 8:
                del self.buffer[:-48000 * 4 // 12]

    def entregar(self, _, frames, info, flags):
        tamanho = frames * 4
        with self.lock:
            chunk = bytes(self.buffer[:tamanho])
            del self.buffer[:tamanho]
            self.pares_entregues += len(chunk) // 4
        return chunk.ljust(tamanho, b'\x00'), pa.paContinue


async def conectar(audio, origem, destino, segundos, relatorio, parar):
    dev = await BleakScanner.find_device_by_filter(e_o_fone, timeout=25)
    if dev is None:
        raise ConnectionError('Aguardando o Basike no modo que anuncia “ligado”.')
    pendentes = deque(maxlen=6)
    evento = asyncio.Event()
    loop = asyncio.get_running_loop()
    encerrado = threading.Event()

    def receber_pcm(data, frames, info, flags):
        if encerrado.is_set():
            return None, pa.paComplete
        pendentes.append(data)
        loop.call_soon_threadsafe(evento.set)
        return None, pa.paContinue

    encoder = av.CodecContext.create('sbc', 'w')
    encoder.sample_rate = 48000
    encoder.layout = 'stereo'
    encoder.format = 's16'
    encoder.bit_rate = 330000
    encoder.open()
    mic = Microfone()
    async with BleakClient(dev, timeout=20) as cli:
        status = await cli.read_gatt_char(ESTADO_AE11, use_cached=False)
        if status[:4] != b'SBC2' or cli.mtu_size < 443:
            raise RuntimeError('Perfil estéreo ou MTU incompatível.')
        with ExitStack() as streams:
            if destino:
                s = audio.open(format=pa.paInt16, channels=2, rate=48000, output=True,
                               output_device_index=destino['index'], frames_per_buffer=512,
                               stream_callback=mic.entregar)
                streams.callback(s.close)
            await cli.start_notify(MIC_AE02, mic.receber)
            try:
                await asyncio.sleep(3)
                s = audio.open(format=pa.paInt16, channels=2, rate=48000, input=True,
                               input_device_index=origem['index'], frames_per_buffer=512,
                               stream_callback=receber_pcm)
                streams.callback(s.close)
                print(f'Saída para o fone: {origem["name"]}', flush=True)
                print('Microfone: ' + (destino['name'] if destino else 'recebido apenas nesta ponte'), flush=True)
                inicio = time.monotonic()
                ultimo_envio = 0.0
                pcm = bytearray()
                enviados = 0
                proximo_relatorio = inicio + 5
                while cli.is_connected and not parar() and (not segundos or time.monotonic()-inicio < segundos):
                    if relatorio and time.monotonic() < inicio + 60 and time.monotonic() >= proximo_relatorio:
                        estado = await cli.read_gatt_char(ESTADO_AE11, use_cached=False)
                        contadores = struct.unpack('<' + 'I' * (len(estado)//4-1), estado[4:])
                        print(f'WASAPI->BLE={enviados}, no fone={contadores}, mic BLE={mic.pacotes}, '
                              f'saltos={mic.saltos}, pico PCM={mic.pico}, pares WASAPI={mic.pares_entregues}', flush=True)
                        mic.pico = 0
                        proximo_relatorio = time.monotonic() + 5
                    if not pendentes:
                        evento.clear()
                        try:
                            await asyncio.wait_for(evento.wait(), 0.25)
                        except TimeoutError:
                            continue
                    if not pendentes:
                        continue
                    pcm.extend(pendentes.popleft())
                    while len(pcm) >= 2048:
                        dados = bytearray()
                        for i in range(0, 2048, 512):
                            f = av.AudioFrame(format='s16', layout='stereo', samples=128)
                            f.sample_rate = 48000
                            f.planes[0].update(bytes(pcm[i:i+512]))
                            for p in encoder.encode(f):
                                dados.extend(bytes(p))
                        del pcm[:2048]
                        if len(dados) != 440:
                            raise RuntimeError('Quadros inesperados do codificador SBC')
                        # WASAPI pode entregar vários blocos em uma chamada. Espalha as escritas
                        # pendentes sem atrasar os blocos que chegam no intervalo normal de 10,67 ms.
                        intervalo = time.monotonic() - ultimo_envio
                        if intervalo < 0.006:
                            await asyncio.sleep(0.006 - intervalo)
                        await cli.write_gatt_char(SAIDA_AE01, dados, response=False)
                        ultimo_envio = time.monotonic()
                        enviados += 1
                print(f'{enviados} pacotes estéreo enviados. Microfone: {mic.pacotes} pacotes, '
                      f'{mic.saltos} saltos, {mic.invalidos} inválidos.', flush=True)
                if not cli.is_connected:
                    raise ConnectionError('O fone desconectou durante o uso.')
            finally:
                encerrado.set()
                if cli.is_connected:
                    await cli.stop_notify(MIC_AE02)


async def manter_conexao(audio, origem, destino, segundos, relatorio, parar):
    while not parar():
        try:
            await conectar(audio, origem, destino, segundos, relatorio, parar)
            return
        except (ConnectionError, TimeoutError, BleakError, OSError) as exc:
            if segundos:
                raise
            print(f'{exc} Nova tentativa em 3 s.', flush=True)
            await asyncio.sleep(3)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--listar', action='store_true')
    p.add_argument('--saida-apps', default='Steam Streaming Speakers', help='saída estéreo usada pelos aplicativos')
    p.add_argument('--destino-mic', help='entrada de reprodução de um cabo virtual, por exemplo CABLE Input')
    p.add_argument('--segundos', type=float, default=0, help='duração, ou 0 para continuar até Ctrl+C')
    p.add_argument('--relatorio', action='store_true', help='mostra contadores do fone e da ponte a cada 5 s')
    p.add_argument('--parar', action='store_true', help='encerra a ponte ativa')
    args = p.parse_args()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenEventW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
    kernel.OpenEventW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    nome_evento = 'Local\\BasikeFON317Parar'
    if args.parar:
        evento = kernel.OpenEventW(2, 0, nome_evento)
        if evento:
            kernel.SetEvent.argtypes = (ctypes.c_void_p,)
            kernel.SetEvent(evento)
            kernel.CloseHandle(evento)
        return
    with pa.PyAudio() as audio:
        devs = dispositivos(audio)
        if args.listar:
            for d in devs:
                if d['isLoopbackDevice'] or d['maxOutputChannels']:
                    print(d['name'], int(d['defaultSampleRate']), 'Hz')
            return
        origem = selecionar(devs, args.saida_apps, True)
        destino = selecionar(devs, args.destino_mic, False) if args.destino_mic else None
        if destino and origem['name'].removesuffix(' [Loopback]') == destino['name']:
            p.error('Escolha dispositivos diferentes para o som dos aplicativos e o retorno do microfone.')
        kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        mutex = kernel.CreateMutexW(None, 0, 'Local\\BasikeFON317Audio')
        if not mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if ctypes.get_last_error() == 183:
                print('A ponte Basike já está aberta.')
                return
            kernel.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
            kernel.CreateEventW.restype = ctypes.c_void_p
            evento = kernel.CreateEventW(None, 1, 0, nome_evento)
            if not evento:
                raise ctypes.WinError(ctypes.get_last_error())
            kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
            def parar():
                return kernel.WaitForSingleObject(evento, 0) == 0
            timer = ctypes.WinDLL('winmm')
            ajuste = timer.timeBeginPeriod(1) == 0
            try:
                asyncio.run(manter_conexao(audio, origem, destino, args.segundos, args.relatorio, parar))
            finally:
                if ajuste:
                    timer.timeEndPeriod(1)
                kernel.CloseHandle(evento)
        finally:
            kernel.CloseHandle(mutex)


if __name__ == '__main__':
    # PortAudio inicializa COM se o chamador ainda não o fez. O BLE precisa de MTA.
    init_apartment(ApartmentType.MULTI_THREADED)
    try:
        main()
    except KeyboardInterrupt:
        pass
    finally:
        uninit_apartment()
