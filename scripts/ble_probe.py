"""Teste BLE do Ba-FON317 com o firmware re-fone (BLE comum, sem o codigo 2.4G).

Busca pelo nome do modelo ou pelo endereco configurado e conta notificacoes durante a conexao.
Com --eco, confirma cinco pacotes pelo canal de eco do SDK, separado do decodificador.
Uso: ble_probe.py [segundos_de_busca] [segundos_escutando] [--eco]
"""
import argparse
import asyncio
import array
import math
import os
import secrets
import struct
import subprocess
import sys
import time

from bleak import BleakClient, BleakScanner

ENDERECO_FONE = os.environ.get("BASIKE_BLE_ADDRESS", "").strip().upper()
NOMES_FONE = {"BA-FON317", "BA-FON317-MOD"}
MIC_AE02 = '0000ae02-0000-1000-8000-00805f9b34fb'


class MedidasMicrofone:
    """Pacotes AE02 do firmware duplex: sequência de 8 bits, extensão e 8 bytes de comando."""

    def __init__(self):
        self.anterior = None
        self.descontinuidades = 0
        self.repetidos = 0
        self.curto = 0
        self.so_comando = 0
        self.com_audio = 0
        self.bytes_codec = 0

    def receber(self, pacote):
        if len(pacote) < 2:
            self.curto += 1
            return
        cabecalho = 2 + (pacote[1] & 7) + 8
        if len(pacote) < cabecalho:
            self.curto += 1
            return
        seq = pacote[0]
        if self.anterior == seq:
            self.repetidos += 1
            return
        if self.anterior is not None and seq != (self.anterior + 1) % 256:
            self.descontinuidades += 1
        self.anterior = seq
        if len(pacote) == cabecalho:
            self.so_comando += 1
        else:
            self.com_audio += 1
            self.bytes_codec += len(pacote) - cabecalho


async def testar_microfone_sbc(cli, segundos, durante=None):
    """Decodifica a captura em RAM, sem reproduzir nem salvar a voz."""
    medidas = MedidasMicrofone()
    fluxo = bytearray()
    invalidos = 0

    def receber(_, pacote):
        nonlocal invalidos
        antes = medidas.com_audio
        medidas.receber(pacote)
        if medidas.com_audio == antes:
            return
        carga = pacote[10 + (pacote[1] & 7):]
        # SBC mono, 48 kHz, 16 blocos, 8 sub-bandas e bitpool 15 do firmware v21.
        if len(carga) % 38 or any(carga[i:i + 3] != b'\x9c\xf1\x0f' for i in range(0, len(carga), 38)):
            invalidos += 1
            return
        fluxo.extend(carga)

    # O primeiro pacote pode chegar antes do retorno de start_notify, e o último durante stop_notify.
    medindo = False

    def durante_janela(car, pacote):
        if medindo:
            receber(car, pacote)

    await cli.start_notify(MIC_AE02, durante_janela)
    inicio = time.monotonic()
    medindo = True
    try:
        if durante:
            await durante()
        else:
            await asyncio.sleep(segundos)
    finally:
        medindo = False
        duracao = time.monotonic() - inicio
        if cli.is_connected:
            await cli.stop_notify(MIC_AE02)
    if not fluxo:
        raise RuntimeError(f'Nenhum quadro SBC v21 confirmado. Pacotes com carga={medidas.com_audio}, '
                           f'formato inesperado={invalidos}, incompletos={medidas.curto}')
    pcm = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-xerror', '-f', 'sbc',
                          '-i', 'pipe:0', '-f', 's16le', 'pipe:1'], input=fluxo,
                         capture_output=True, check=True, timeout=15).stdout
    amostras = array.array('h')
    amostras.frombytes(pcm)
    quadros = len(fluxo) // 38
    if len(amostras) != 128 * quadros:
        raise RuntimeError('Contagem PCM diferente da esperada para os quadros SBC')
    rms = math.sqrt(sum(x * x for x in amostras) / len(amostras))
    print(f'Microfone SBC mono 48 kHz: {len(amostras) / 48000:.3f} s decodificados em {duracao:.3f} s, '
          f'{medidas.com_audio} pacotes, {medidas.descontinuidades} saltos, {medidas.repetidos} repetidos, '
          f'{medidas.curto} incompletos, {invalidos} com formato inesperado. '
          f'Pico PCM={max(map(abs, amostras))}, RMS={rms:.1f}')
    if not cli.is_connected or invalidos or medidas.curto or medidas.descontinuidades or not any(amostras):
        return 3
    # Uma pausa longa pode ocultar uma volta inteira do contador de 8 bits.
    # Aceita a incerteza das bordas da janela e 1% de diferença entre os relógios.
    tempo_pcm = len(amostras) / 48000
    if abs(tempo_pcm - duracao) > 0.032 + duracao * 0.01:
        print('A duracao de audio recebida divergiu da janela de captura.')
        return 3
    return 0


async def testar_estereo(cli, segundos):
    """Exercita o decodificador do fone com dois tons baixos e mede a captura simultânea."""
    status_uuid = '0000ae11-0000-1000-8000-00805f9b34fb'
    speaker_uuid = '0000ae01-0000-1000-8000-00805f9b34fb'
    async def ler_contadores():
        valor = await cli.read_gatt_char(status_uuid, use_cached=False)
        if len(valor) not in (24, 32) or valor[:4] != b'SBC2':
            raise RuntimeError('O fone precisa oferecer a reprodução SBC da v22')
        return struct.unpack('<' + 'I' * ((len(valor) - 4) // 4), valor[4:])

    await ler_contadores()
    if cli.mtu_size < 443:
        raise RuntimeError(f'MTU {cli.mtu_size} insuficiente para quatro quadros de reprodução')
    tom = f'aevalsrc=0.02*sin(2*PI*440*t)|0.02*sin(2*PI*880*t):s=48000:d={segundos}'
    carga = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', tom, '-ac', '2',
                            '-c:a', 'sbc', '-b:a', '330000', '-f', 'sbc', 'pipe:1'],
                           capture_output=True, check=True).stdout
    if not carga or len(carga) % 110 or any(carga[i:i+3] != b'\x9c\xf9\x31' for i in range(0,len(carga),110)):
        raise RuntimeError('Formato SBC de saída inesperado')
    antes = None
    tempo_envio = None
    async def reproduzir():
        nonlocal antes, tempo_envio
        # O próprio fone reproduz o aviso de conexão antes de liberar o mixer.
        await asyncio.sleep(3.0)
        antes = await ler_contadores()
        inicio = time.monotonic()
        for i in range(0, len(carga), 440):
            prazo = inicio + (i // 110) * 128 / 48000
            await asyncio.sleep(max(0, prazo - time.monotonic()))
            await cli.write_gatt_char(speaker_uuid, carga[i:i+440], response=False)
        tempo_envio = time.monotonic() - inicio
        print(f'Envio estéreo de {len(carga)//110} quadros em {tempo_envio:.3f} s')
        await asyncio.sleep(0.25)
    mic_rc = await testar_microfone_sbc(cli, segundos, durante=reproduzir)
    depois = await ler_contadores()
    delta = [(b - a) & 0xffffffff for a,b in zip(antes,depois)]
    aceitos, descartados, pcm, esquerdo, direito = delta[:5]
    dac_com_sinal = True
    if len(delta) == 7:
        print(f'Entrada do DAC: {delta[5]} pares de amostras, {delta[6]} com sinal')
        dac_com_sinal = delta[6] > 0
    hz_l = esquerdo * 48000 / pcm if pcm else 0
    hz_r = direito * 48000 / pcm if pcm else 0
    print(f'No fone: {aceitos} quadros SBC aceitos, {descartados} descartados, '
          f'{pcm} pares de amostras PCM antes do mixer, canais {hz_l:.1f} Hz e {hz_r:.1f} Hz')
    quadros = len(carga) // 110
    duracao_pcm = quadros * 128 / 48000
    # A síntese e o filtro SBC têm um transiente de cerca de seis cruzamentos no início.
    margem_hz = 6 / duracao_pcm
    return 0 if (not mic_rc and dac_com_sinal and aceitos == quadros and not descartados and pcm >= (quadros-1)*128
                 and abs(tempo_envio-duracao_pcm) < 0.05 + 0.01*duracao_pcm
                 and abs(hz_l-440) < 10+margem_hz and abs(hz_r-880) < 15+margem_hz) else 3


def e_o_fone(dev, adv):
    if ENDERECO_FONE:
        return dev.address.upper() == ENDERECO_FONE
    return (adv.local_name or dev.name or "").upper() in NOMES_FONE


async def testar_eco(cli):
    # AE03 -> AE05 e o eco do SDK. AE01 alimentaria o decodificador de audio.
    base = '-0000-1000-8000-00805f9b34fb'
    service = cli.services.get_service('0000ae30' + base)
    if service is None:
        raise RuntimeError('servico AE30 ausente')
    tx = service.get_characteristic('0000ae03' + base)
    rx = service.get_characteristic('0000ae05' + base)
    if not tx or 'write-without-response' not in tx.properties or not rx or 'indicate' not in rx.properties:
        raise RuntimeError('perfil de eco do SDK ausente')
    reply = asyncio.Queue()
    await cli.start_notify(rx, lambda _, data: reply.put_nowait(bytes(data)))
    try:
        for _ in range(5):
            payload = secrets.token_bytes(16)
            start = time.monotonic()
            await cli.write_gatt_char(tx, payload, response=False)
            echoed = await asyncio.wait_for(reply.get(), timeout=4)
            if echoed != payload:
                raise RuntimeError('eco diferente do pacote enviado')
            print(f'eco confirmado em {(time.monotonic()-start)*1000:.0f} ms', flush=True)
            await asyncio.sleep(0.5)
    finally:
        if cli.is_connected:
            await cli.stop_notify(rx)


async def main():
    parser = argparse.ArgumentParser(description='Procura o Basike e testa o perfil BLE.')
    parser.add_argument('busca', type=float, nargs='?', default=15)
    parser.add_argument('escuta', type=float, nargs='?', default=10)
    parser.add_argument('--eco', action='store_true', help='testa ida e volta nas caracteristicas de eco')
    parser.add_argument('--microfone-sbc', action='store_true', help='decodifica o microfone da v21 em RAM')
    parser.add_argument('--estereo', action='store_true', help='testa reprodução estéreo e captura simultânea na v22')
    args = parser.parse_args()
    t_busca, t_escuta = args.busca, args.escuta
    print(f'procurando por {t_busca:.0f} s...')
    alvo = asyncio.get_running_loop().create_future()

    def detectar(dev, adv):
        if e_o_fone(dev, adv) and not alvo.done():
            alvo.set_result((dev, adv))

    async with BleakScanner(detection_callback=detectar):
        try:
            dev, adv = await asyncio.wait_for(alvo, timeout=t_busca)
        except TimeoutError:
            print('fone nao encontrado nesta busca')
            return 2
    print(f'FONE: {dev.address} nome={adv.local_name or dev.name!r} rssi={adv.rssi} '
          f'servicos no anuncio recebido={adv.service_uuids}', flush=True)
    print('conectando...')
    t0 = time.time()
    async with BleakClient(dev, timeout=20, winrt={'use_cached_services': False}) as cli:
        print(f'conectado em {time.time() - t0:.1f} s; MTU = {cli.mtu_size}')
        notif = []
        for s in cli.services:
            print(f'servico {s.uuid}  {s.description}')
            for c in s.characteristics:
                print(f'   carac {c.uuid}  handle {c.handle}  {",".join(c.properties)}')
                if 'notify' in c.properties or 'indicate' in c.properties:
                    notif.append(c)
        if args.eco:
            await testar_eco(cli)
        if args.estereo:
            return await testar_estereo(cli, t_escuta)
        if args.microfone_sbc:
            return await testar_microfone_sbc(cli, t_escuta)
        cont = {}
        mic = MedidasMicrofone()

        def cb(car, data):
            n, b = cont.get(car.uuid, (0, 0))
            cont[car.uuid] = (n + 1, b + len(data))
            if car.uuid == MIC_AE02:
                mic.receber(data)

        for c in notif:
            try:
                await cli.start_notify(c, cb)
            except Exception as e:
                print(f'   (nao deu para assinar {c.uuid}: {e})')
        print(f'escutando por {t_escuta:.0f} s...')
        await asyncio.sleep(t_escuta)
        if MIC_AE02 in cont:
            print(f'Microfone AE02: {mic.com_audio} pacotes com carga de codec '
                  f'({mic.bytes_codec} bytes), {mic.so_comando} so de comando, '
                  f'{mic.repetidos} repetidos, {mic.descontinuidades} saltos de sequencia, '
                  f'{mic.curto} incompletos')
        if not cli.is_connected:
            print('conexao caiu durante a escuta')
            return 3
        for u, (n, b) in cont.items():
            print(f'   {u}: {n} pacotes, {b} bytes = {b * 8 / t_escuta / 1000:.1f} kbps')
        if not cont:
            print('   nenhuma notificacao recebida durante a escuta')
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
