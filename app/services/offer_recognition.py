import base64
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

from app.core.price_parser import PriceCandidate, parse_prices, recognize_plan
from app.core.state_machine import WorkflowError


WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Await-Operation($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    Write-Output '{"error":"OCR_LANGUAGE_MISSING"}'
    exit
}
$file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:ACCRE_OCR_IMAGE)) ([Windows.Storage.StorageFile])
$stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Await-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result = Await-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        @{language = $engine.RecognizerLanguage.LanguageTag; lines = @($result.Lines | ForEach-Object { $_.Text })} |
            ConvertTo-Json -Compress
    } finally {
        $bitmap.Dispose()
    }
} finally {
    $stream.Dispose()
}
"""


@dataclass(frozen=True)
class PriceReading:
    language: str
    plan: str
    period: str | None
    candidates: tuple[PriceCandidate, ...]


def read_price_image(source):
    """Recognize a user-selected image locally using Windows' installed OCR language."""
    image = source if isinstance(source, QImage) else None
    reader = None if image is not None else QImageReader(str(source))
    if reader:
        reader.setAutoTransform(True)
    size = image.size() if image is not None else reader.size()
    if not size.isValid() or size.width() * size.height() > 50_000_000:
        raise WorkflowError('Ảnh không đọc được hoặc quá lớn. Chọn ảnh PNG/JPG hoặc ảnh đã cắt vùng giá.')
    if max(size.width(), size.height()) > 3200:
        target = size.scaled(3200, 3200, Qt.AspectRatioMode.KeepAspectRatio)
        if reader:
            reader.setScaledSize(target)
        else:
            image = image.scaled(target, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if reader:
        image = reader.read()
    if image.isNull():
        raise WorkflowError('Không giải mã được ảnh bảng giá đã chọn.')

    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = base64.b64encode(WINDOWS_OCR.encode('utf-16-le')).decode('ascii')
    with TemporaryDirectory(prefix='accre-price-ocr-') as folder:
        local_image = Path(folder) / 'price.png'
        if not image.save(str(local_image), 'PNG'):
            raise WorkflowError('Không thể chuẩn bị ảnh để đọc bảng giá.')
        try:
            result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                                    env=os.environ | {'ACCRE_OCR_IMAGE': str(local_image)},
                                    capture_output=True, encoding='utf-8', errors='replace', timeout=30,
                                    creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            data = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            raise WorkflowError('Windows OCR không đọc được ảnh. Kiểm tra hỗ trợ OCR và thử lại với ảnh PNG rõ nét.') from error
    if data.get('error') == 'OCR_LANGUAGE_MISSING':
        raise WorkflowError('Windows chưa có ngôn ngữ OCR phù hợp. Cài gói nhận dạng văn bản trong Settings của Windows.')
    return data['language'], tuple(line for line in data['lines'] if line and line.strip())


def recognize_offer_image(source):
    language, lines = read_price_image(source)
    plan, period = recognize_plan(lines)
    return PriceReading(language, plan, period, tuple(parse_prices(lines)))
