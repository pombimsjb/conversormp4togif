# Conversor MP4 → GIF (Windows)

Aplicativo desktop que:

- Permite selecionar uma pasta
- Encontra todos os arquivos `.mp4` na pasta selecionada
- Converte cada MP4 em GIF com FPS configurável
- Após converter, comprime/otimiza cada GIF e exibe o status no log
- Salva os GIFs em uma subpasta `gifs`

## Dica para ficar leve (ex.: ~20MB)

GIF de vídeo 2K tende a ficar enorme. Para reduzir:

- Diminua a **Largura máx (px)** (ex.: 960, 720 ou 480)
- Reduza o **FPS** (ex.: 10, 8 ou 6)
- Defina **Tamanho máx (MB)** (ex.: 20) para o app tentar reduzir automaticamente (pode perder qualidade)

## Pré-requisitos

- Python 3.9+ (para rodar via código)
- FFmpeg disponível no PATH **ou** variável de ambiente `FFMPEG_PATH` apontando para `ffmpeg.exe`
- Alternativa (sem instalar): colocar o `ffmpeg.exe` ao lado do executável, ou em `.\ffmpeg\ffmpeg.exe` (o app tenta localizar nessas pastas)
- (Opcional, recomendado) Gifsicle no PATH **ou** variável de ambiente `GIFSICLE_PATH` apontando para `gifsicle.exe` (otimização lossless). Sem ele, o app faz compressão via FFmpeg (re-encode com redução de paleta).

## Como rodar

```powershell
python .\main.py
```

## Como gerar o executável (PyInstaller)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install pyinstaller
pyinstaller --noconsole --onefile --name "ConversorMP4GIF" .\main.py
```

O executável gerado ficará em:

- `.\dist\ConversorMP4GIF.exe`
