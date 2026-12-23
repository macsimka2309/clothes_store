import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
 title: "ПринтЛаб — исследование спроса",
 description: "Проверяйте интерес к авторским принтам и готовность платить до производства.",
};
export default function RootLayout({children}: Readonly<{children:React.ReactNode}>) {
 return <html lang="ru"><body>{children}</body></html>;
}
