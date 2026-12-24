using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace KarakosSetup
{
    public static class Brand
    {
        public static readonly Color BandGround = Color.FromArgb(255, 29, 22, 18);     // #1D1612
        public static readonly Color BandGlow = Color.FromArgb(128, 224, 163, 92);    // #E0A35C at 50%
        public static readonly Color BandText = Color.FromArgb(255, 242, 227, 209);   // #F2E3D1
        public static readonly Color MarkGold = Color.FromArgb(255, 224, 163, 92);    // #E0A35C
        public static readonly Color RayOff = Color.FromArgb(255, 109, 82, 53);       // #6D5235
        public static readonly Color RayOn = Color.FromArgb(255, 255, 198, 127);      // #FFC67F
        public static readonly Color RayReduced = Color.FromArgb(255, 185, 138, 82);  // #B98A52
        public static readonly Color TrayLight = Color.FromArgb(255, 150, 80, 15);    // #96500F
        public static readonly Color TrayDark = Color.FromArgb(255, 255, 198, 127);   // #FFC67F
        public static readonly Color TrayStopped = Color.FromArgb(255, 107, 107, 107);// #6B6B6B
        public static readonly Color TrayBadgeRed = Color.FromArgb(255, 200, 48, 38);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyIcon(IntPtr hIcon);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SystemParametersInfo(uint uiAction, uint uiParam, ref bool pvParam, uint fWinIni);

        private const uint SPI_GETCLIENTAREAANIMATION = 0x1042;

        public static bool IsReducedMotion()
        {
            try
            {
                bool animEnabled = true;
                if (SystemParametersInfo(SPI_GETCLIENTAREAANIMATION, 0, ref animEnabled, 0))
                {
                    return !animEnabled;
                }
            }
            catch
            {
            }
            return false;
        }

        public static bool IsLightTaskbar()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", false))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("SystemUsesLightTheme");
                        if (val is int)
                        {
                            return ((int)val) != 0;
                        }
                    }
                }
            }
            catch
            {
            }
            return true;
        }

        public static Color BlendColor(Color a, Color b, float t)
        {
            if (t < 0f) t = 0f;
            if (t > 1f) t = 1f;
            int r = (int)Math.Round(a.R + (b.R - a.R) * t);
            int g = (int)Math.Round(a.G + (b.G - a.G) * t);
            int bl = (int)Math.Round(a.B + (b.B - a.B) * t);
            int al = (int)Math.Round(a.A + (b.A - a.A) * t);
            return Color.FromArgb(al, r, g, bl);
        }

        // Exact Karakos mark geometry from wizard/js/dom.js (viewBox 40 50 1746 1134).
        private static GraphicsPath CreateBracePath(bool flip)
        {
            GraphicsPath p = new GraphicsPath();
            PointF[] pts = new PointF[]
            {
                new PointF(278f, 72f),
                new PointF(705f, 72f),
                new PointF(859f, 226f),
                new PointF(859f, 238f),
                new PointF(760f, 238f),
                new PointF(705f, 178f),
                new PointF(460f, 178f),
                new PointF(552f, 332f),
                new PointF(859f, 332f),
                new PointF(859f, 435f),
                new PointF(495f, 435f)
            };
            if (flip)
            {
                for (int i = 0; i < pts.Length; i++)
                {
                    pts[i] = new PointF(1826f - pts[i].X, pts[i].Y);
                }
            }
            p.AddPolygon(pts);
            return p;
        }

        private static GraphicsPath CreateCenterTrianglePath()
        {
            GraphicsPath p = new GraphicsPath();
            p.FillMode = FillMode.Alternate;
            p.AddPolygon(new PointF[]
            {
                new PointF(546f, 515f),
                new PointF(1280f, 515f),
                new PointF(913f, 1116f)
            });
            p.AddPolygon(new PointF[]
            {
                new PointF(728f, 616f),
                new PointF(913f, 922f),
                new PointF(1098f, 616f)
            });
            return p;
        }

        private static PointF[] GetRayPolygon(int index)
        {
            PointF[][] half = new PointF[][]
            {
                new PointF[] { new PointF(135f, 610f), new PointF(457f, 530f), new PointF(510f, 615f), new PointF(162f, 710f) },
                new PointF[] { new PointF(60f, 967f),  new PointF(552f, 685f), new PointF(604f, 770f), new PointF(112f, 1055f) },
                new PointF[] { new PointF(397f, 1092f),new PointF(644f, 838f), new PointF(698f, 922f), new PointF(467f, 1162f) }
            };
            if (index < 3)
            {
                return half[index];
            }
            PointF[] src = half[5 - index];
            PointF[] flipped = new PointF[src.Length];
            for (int i = 0; i < src.Length; i++)
            {
                flipped[i] = new PointF(1826f - src[i].X, src[i].Y);
            }
            return flipped;
        }

        public static void DrawMark(
            Graphics g,
            RectangleF bounds,
            int litRays,
            bool busy,
            float busyPhase,
            Color baseColor,
            Color rayOffColor,
            Color rayOnColor,
            bool reducedMotion,
            bool trayOnlyLongRays,
            bool trayShowRays)
        {
            GraphicsState state = g.Save();
            g.SmoothingMode = SmoothingMode.AntiAlias;

            float scale = Math.Min(bounds.Width / 1746f, bounds.Height / 1134f);
            float ox = bounds.X + (bounds.Width - 1746f * scale) / 2f - 40f * scale;
            float oy = bounds.Y + (bounds.Height - 1134f * scale) / 2f - 50f * scale;
            g.TranslateTransform(ox, oy);
            g.ScaleTransform(scale, scale);

            using (SolidBrush baseBrush = new SolidBrush(baseColor))
            {
                using (GraphicsPath b1 = CreateBracePath(false))
                {
                    g.FillPath(baseBrush, b1);
                }
                using (GraphicsPath b2 = CreateBracePath(true))
                {
                    g.FillPath(baseBrush, b2);
                }
                using (GraphicsPath tri = CreateCenterTrianglePath())
                {
                    g.FillPath(baseBrush, tri);
                }
            }

            for (int i = 0; i < 6; i++)
            {
                if (trayOnlyLongRays)
                {
                    if (!trayShowRays || (i != 1 && i != 4))
                    {
                        continue;
                    }
                }
                Color c;
                if (trayOnlyLongRays)
                {
                    c = baseColor;
                }
                else if (i < litRays)
                {
                    c = rayOnColor;
                }
                else if (busy && i == litRays)
                {
                    c = reducedMotion ? RayReduced : BlendColor(rayOffColor, rayOnColor, busyPhase);
                }
                else
                {
                    c = rayOffColor;
                }
                using (SolidBrush rb = new SolidBrush(c))
                using (GraphicsPath rp = new GraphicsPath())
                {
                    rp.AddPolygon(GetRayPolygon(i));
                    g.FillPath(rb, rp);
                }
            }

            g.Restore(state);
        }

        public static void DrawBand(
            Graphics g,
            Rectangle bounds,
            int litRays,
            bool busy,
            float busyPhase,
            bool highContrast,
            bool reducedMotion,
            float scale)
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;

            Color bg = highContrast ? SystemColors.Window : BandGround;
            Color fg = highContrast ? SystemColors.WindowText : BandText;
            Color markColor = highContrast ? SystemColors.WindowText : MarkGold;
            Color offColor = highContrast ? SystemColors.GrayText : RayOff;
            Color onColor = highContrast ? SystemColors.Highlight : RayOn;

            using (SolidBrush bgBrush = new SolidBrush(bg))
            {
                g.FillRectangle(bgBrush, bounds);
            }

            if (!highContrast)
            {
                // Radial glow of #E0A35C from 50% to 0%, centered at 88% width and 20% above top edge.
                float cx = bounds.X + bounds.Width * 0.88f;
                float cy = bounds.Y - bounds.Height * 0.20f;
                float rx = bounds.Width * 0.55f;
                float ry = bounds.Height * 1.9f;
                using (GraphicsPath glowPath = new GraphicsPath())
                {
                    glowPath.AddEllipse(cx - rx, cy - ry, rx * 2f, ry * 2f);
                    using (PathGradientBrush pgb = new PathGradientBrush(glowPath))
                    {
                        pgb.CenterPoint = new PointF(cx, cy);
                        pgb.CenterColor = BandGlow;
                        pgb.SurroundColors = new Color[] { Color.FromArgb(0, 224, 163, 92) };
                        g.SetClip(bounds);
                        g.FillPath(pgb, glowPath);
                        g.ResetClip();
                    }
                }
            }
            else
            {
                using (Pen borderPen = new Pen(SystemColors.WindowText, 1f))
                {
                    g.DrawLine(borderPen, bounds.Left, bounds.Bottom - 1, bounds.Right, bounds.Bottom - 1);
                }
            }

            float markW = 72f * scale;
            float markH = markW * (1134f / 1746f);
            float markX = bounds.X + 24f * scale;
            float markY = bounds.Y + (bounds.Height - markH) / 2f;
            RectangleF markRect = new RectangleF(markX, markY, markW, markH);
            DrawMark(g, markRect, litRays, busy, busyPhase, markColor, offColor, onColor, reducedMotion, false, false);

            float textX = markX + markW + 16f * scale;
            using (Font wordFont = new Font("Segoe UI Semibold", 20f * scale, FontStyle.Regular, GraphicsUnit.Pixel))
            using (SolidBrush wordBrush = new SolidBrush(fg))
            {
                SizeF sz = g.MeasureString("Karakos", wordFont);
                float textY = bounds.Y + (bounds.Height - sz.Height) / 2f;
                g.DrawString("Karakos", wordFont, wordBrush, textX, textY);
            }
        }

        public static Icon CreateTrayIcon(TrayState state, bool lightTaskbar, int size)
        {
            using (Bitmap bmp = new Bitmap(size, size, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.Clear(Color.Transparent);

                Color fg;
                if (state == TrayState.Stopped)
                {
                    fg = TrayStopped;
                }
                else
                {
                    fg = lightTaskbar ? TrayLight : TrayDark;
                }
                bool showRays = (state == TrayState.Running);
                float pad = size * 0.04f;
                RectangleF rect = new RectangleF(pad, pad, size - pad * 2f, size - pad * 2f);
                DrawMark(g, rect, 6, false, 0f, fg, fg, fg, true, true, showRays);

                if (state == TrayState.Trouble)
                {
                    float badgeSize = Math.Max(7f, size * 0.56f);
                    float bx = size - badgeSize;
                    float by = 0f;
                    using (SolidBrush red = new SolidBrush(TrayBadgeRed))
                    {
                        g.FillEllipse(red, bx, by, badgeSize, badgeSize);
                    }
                    using (Font f = new Font("Segoe UI", badgeSize * 0.72f, FontStyle.Bold, GraphicsUnit.Pixel))
                    using (SolidBrush white = new SolidBrush(Color.White))
                    using (StringFormat sf = new StringFormat())
                    {
                        sf.Alignment = StringAlignment.Center;
                        sf.LineAlignment = StringAlignment.Center;
                        g.DrawString("!", f, white, new RectangleF(bx, by + 0.5f, badgeSize, badgeSize), sf);
                    }
                }

                IntPtr hIcon = bmp.GetHicon();
                Icon clone = (Icon)Icon.FromHandle(hIcon).Clone();
                DestroyIcon(hIcon);
                return clone;
            }
        }

        public static Icon CreateAppIcon(int size)
        {
            using (Bitmap bmp = new Bitmap(size, size, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.Clear(Color.Transparent);
                using (SolidBrush bg = new SolidBrush(BandGround))
                {
                    g.FillRectangle(bg, 0, 0, size, size);
                }
                float pad = size * 0.12f;
                RectangleF rect = new RectangleF(pad, pad, size - pad * 2f, size - pad * 2f);
                DrawMark(g, rect, 6, false, 0f, MarkGold, RayOff, RayOn, true, false, false);

                IntPtr hIcon = bmp.GetHicon();
                Icon clone = (Icon)Icon.FromHandle(hIcon).Clone();
                DestroyIcon(hIcon);
                return clone;
            }
        }
    }
}
