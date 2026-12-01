# Extrator de áudio local

Aplicativo gráfico simples para extrair/converter a faixa de áudio de um arquivo
de vídeo local/web para MP3, M4A, WAV ou OPUS. Ele não baixa vídeos:
escolha um arquivo que você tenha direito ou autorização para processar.

## Requisitos

- Python 3.10 ou superior, com Tkinter instalado.
- FFmpeg instalado e disponível no `PATH` (`ffmpeg` deve funcionar no terminal).

No Ubuntu/Debian, instale o FFmpeg com `sudo apt install ffmpeg`. Em outras
distribuições, instale-o pelo gerenciador de pacotes correspondente. No Windows,
instale uma distribuição do FFmpeg e adicione a pasta `bin` ao `PATH`.

## Executar

Na pasta do projeto:

```bash
python3 extrair_audio.py
```

Escolha o vídeo local, o formato e o destino; depois clique em **Extrair áudio**.
O processamento ocorre em segundo plano para manter a janela responsiva.

## Testes

```bash
python3 -m unittest discover -s tests -v
```
