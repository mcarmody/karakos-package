param(
    [Parameter(Mandatory = $true)]
    [string]$OutFile
)

$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Drawing

function New-MarkBitmap {
    param([int]$Size)

    $bmp = New-Object System.Drawing.Bitmap($Size, $Size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    # Dark rounded tile behind the mark for legibility at every taskbar/Explorer size.
    $bg = [System.Drawing.Color]::FromArgb(255, 29, 22, 18)
    $bgBrush = New-Object System.Drawing.SolidBrush($bg)
    $r = [Math]::Max(2.0, $Size * 0.18)
    $d = $r * 2.0
    $tile = New-Object System.Drawing.Drawing2D.GraphicsPath
    $s = [float]$Size
    $tile.AddArc(0, 0, $d, $d, 180, 90)
    $tile.AddArc($s - $d, 0, $d, $d, 270, 90)
    $tile.AddArc($s - $d, $s - $d, $d, $d, 0, 90)
    $tile.AddArc(0, $s - $d, $d, $d, 90, 90)
    $tile.CloseFigure()
    $g.FillPath($bgBrush, $tile)
    $tile.Dispose()
    $bgBrush.Dispose()

    # Exact Karakos mark geometry from wizard/js/dom.js (viewBox 40 50 1746 1134).
    $pad = $Size * 0.10
    $availW = $Size - ($pad * 2.0)
    $availH = $Size - ($pad * 2.0)
    $scale = [Math]::Min($availW / 1746.0, $availH / 1134.0)
    $ox = ($Size - (1746.0 * $scale)) / 2.0 - (40.0 * $scale)
    $oy = ($Size - (1134.0 * $scale)) / 2.0 - (50.0 * $scale)

    $markColor = [System.Drawing.Color]::FromArgb(255, 224, 163, 92)
    $rayColor = [System.Drawing.Color]::FromArgb(255, 255, 198, 127)
    $markBrush = New-Object System.Drawing.SolidBrush($markColor)
    $rayBrush = New-Object System.Drawing.SolidBrush($rayColor)

    $g.TranslateTransform([float]$ox, [float]$oy)
    $g.ScaleTransform([float]$scale, [float]$scale)

    # Top braces (left and mirrored right).
    function Add-Brace {
        param([bool]$Flip)
        $p = New-Object System.Drawing.Drawing2D.GraphicsPath
        $pts = @(
            [System.Drawing.PointF]::new(278, 72),
            [System.Drawing.PointF]::new(705, 72),
            [System.Drawing.PointF]::new(859, 226),
            [System.Drawing.PointF]::new(859, 238),
            [System.Drawing.PointF]::new(760, 238),
            [System.Drawing.PointF]::new(705, 178),
            [System.Drawing.PointF]::new(460, 178),
            [System.Drawing.PointF]::new(552, 332),
            [System.Drawing.PointF]::new(859, 332),
            [System.Drawing.PointF]::new(859, 435),
            [System.Drawing.PointF]::new(495, 435)
        )
        if ($Flip) {
            for ($i = 0; $i -lt $pts.Count; $i++) {
                $pts[$i] = [System.Drawing.PointF]::new(1826.0 - $pts[$i].X, $pts[$i].Y)
            }
        }
        $p.AddPolygon($pts)
        $g.FillPath($markBrush, $p)
        $p.Dispose()
    }

    Add-Brace -Flip $false
    Add-Brace -Flip $true

    # Center triangle with even-odd cutout.
    $tri = New-Object System.Drawing.Drawing2D.GraphicsPath
    $tri.FillMode = [System.Drawing.Drawing2D.FillMode]::Alternate
    $tri.AddPolygon(@(
        [System.Drawing.PointF]::new(546, 515),
        [System.Drawing.PointF]::new(1280, 515),
        [System.Drawing.PointF]::new(913, 1116)
    ))
    $tri.AddPolygon(@(
        [System.Drawing.PointF]::new(728, 616),
        [System.Drawing.PointF]::new(913, 922),
        [System.Drawing.PointF]::new(1098, 616)
    ))
    $g.FillPath($markBrush, $tri)
    $tri.Dispose()

    # Six rays (left 3 and mirrored right 3).
    $rays = @(
        @(@(135,610), @(457,530), @(510,615), @(162,710)),
        @(@(60,967),  @(552,685), @(604,770), @(112,1055)),
        @(@(397,1092),@(644,838), @(698,922), @(467,1162))
    )
    foreach ($poly in $rays) {
        $l = New-Object System.Drawing.Drawing2D.GraphicsPath
        $l.AddPolygon(@(
            [System.Drawing.PointF]::new($poly[0][0], $poly[0][1]),
            [System.Drawing.PointF]::new($poly[1][0], $poly[1][1]),
            [System.Drawing.PointF]::new($poly[2][0], $poly[2][1]),
            [System.Drawing.PointF]::new($poly[3][0], $poly[3][1])
        ))
        $g.FillPath($rayBrush, $l)
        $l.Dispose()

        $rr = New-Object System.Drawing.Drawing2D.GraphicsPath
        $rr.AddPolygon(@(
            [System.Drawing.PointF]::new(1826 - $poly[0][0], $poly[0][1]),
            [System.Drawing.PointF]::new(1826 - $poly[1][0], $poly[1][1]),
            [System.Drawing.PointF]::new(1826 - $poly[2][0], $poly[2][1]),
            [System.Drawing.PointF]::new(1826 - $poly[3][0], $poly[3][1])
        ))
        $g.FillPath($rayBrush, $rr)
        $rr.Dispose()
    }

    $rayBrush.Dispose()
    $markBrush.Dispose()
    $g.Dispose()
    return $bmp
}

$sizes = @(16, 20, 24, 32, 48, 256)
$pngs = @()
foreach ($sz in $sizes) {
    $bmp = New-MarkBitmap -Size $sz
    $ms = New-Object System.IO.MemoryStream
    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
    $pngs += ,([PSCustomObject]@{ Size = $sz; Bytes = $ms.ToArray() })
    $ms.Dispose()
    $bmp.Dispose()
}

$outDir = Split-Path -Parent $OutFile
if ($outDir -and -not (Test-Path $outDir)) {
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
}

$fs = New-Object System.IO.FileStream($OutFile, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write)
$bw = New-Object System.IO.BinaryWriter($fs)

# ICONDIR header
$bw.Write([uint16]0)
$bw.Write([uint16]1)
$bw.Write([uint16]$pngs.Count)

$offset = 6 + (16 * $pngs.Count)
foreach ($entry in $pngs) {
    $dim = if ($entry.Size -ge 256) { [byte]0 } else { [byte]$entry.Size }
    $bw.Write($dim)
    $bw.Write($dim)
    $bw.Write([byte]0)
    $bw.Write([byte]0)
    $bw.Write([uint16]1)
    $bw.Write([uint16]32)
    $bw.Write([uint32]$entry.Bytes.Length)
    $bw.Write([uint32]$offset)
    $offset += $entry.Bytes.Length
}

foreach ($entry in $pngs) {
    $bw.Write($entry.Bytes)
}

$bw.Flush()
$bw.Close()
$fs.Close()
Write-Output "Wrote icon: $OutFile ($($pngs.Count) sizes)"
