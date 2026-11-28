# Firmware experimental v23

O FON-317 testado usa o Jieli JL701N (BR28) com flash de 1 MiB. O firmware original contém dois aplicativos. A v23 adapta o aplicativo usado pelo modo 2,4 GHz para anunciar um serviço BLE de áudio. Na unidade testada, a imagem híbrida preservou a parte original que atende Bluetooth convencional e PC/USB.

O [patch v23](v23.patch) contém as alterações de código sobre o [SDK LiteEMF para o JL701N](https://github.com/LiteEMF/JL701n_wireless_mic_duplex/tree/9e2bae65a1bbcf074cf6bf4e36fa6854deb13f70). Aplique-o em um checkout limpo do commit indicado. A partir da raiz deste repositório:

```powershell
git clone https://github.com/LiteEMF/JL701n_wireless_mic_duplex.git sdk
git -C sdk checkout --detach 9e2bae65a1bbcf074cf6bf4e36fa6854deb13f70
$patch = (Resolve-Path .\firmware\v23.patch).Path
git -C sdk apply --check --ignore-space-change $patch
git -C sdk apply --ignore-space-change $patch
```

## Compilação para desenvolvimento

O ambiente original usou Windows, compilador Jieli **pi32v2 2.5.3** em `C:\JL` e o alvo `ac701n`. Use um caminho sem espaços para o repositório e para o SDK. O auxiliar [mkdirp.bat](../tools/mkdirp.bat) substitui o utilitário de criação de pastas do SDK. O comando abaixo chama somente a compilação e substitui a etapa de download do SDK por `echo`.

```powershell
$mkdir = (Resolve-Path .\tools\mkdirp.bat).Path
$env:Path = "C:\JL\pi32\bin;$env:Path"
Push-Location sdk
try {
    .\tools\utils\make.exe ac701n -j2 "MKDIR=$mkdir" "RUN_POST_SCRIPT=cmd /c echo"
} finally {
    Pop-Location
}
```

O resultado da linkedição é `sdk/cpu/br28/tools/sdk.elf`. Na construção da unidade de teste, o aplicativo de áudio foi extraído das seções `.text`, `.data`, `.moveable_slot`, `.data_code`, `.overlay_aec`, `.overlay_aac` e `.psr_data_code`, nessa ordem. O aplicativo original de Bluetooth/USB começava no deslocamento `0x64000` dentro do arquivo combinado `app.bin`.

**Para quem tem um fone de fábrica:** esta publicação fornece a ponte e as alterações de código. A montagem e a instalação de uma imagem para outra unidade exigem um backup próprio, a confirmação do layout e um procedimento de recuperação compatível. O ELF é apenas o aplicativo compilado. Ainda não há um instalador público de firmware nem uma imagem universal validada. As cópias integrais da flash contêm configurações específicas da unidade, inclusive dados de pareamento.

## Interface da ponte

| Serviço ou característica | Uso na v23 |
| --- | --- |
| `AE30` | Serviço GATT usado para o áudio |
| `AE01` | PC envia até quatro quadros SBC estéreo de 110 bytes por escrita, a 48 kHz e bitpool 49 |
| `AE02` | Fone envia notificações com o áudio mono do microfone |
| `AE11` | Leitura da identificação `SBC2` e dos contadores de recepção, descarte e decodificação |

A ponte exige MTU de pelo menos 443 bytes para os pacotes de reprodução. No fone testado, o microfone continuou ativo durante a reprodução estéreo.
