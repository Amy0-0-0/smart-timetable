import "./globals.css";

export const metadata = {
  title: "Smart Timetable",
  description: "University timetable: upload, generate, publish and view.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
