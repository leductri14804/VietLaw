/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        // Serif accents for the legal aesthetic (headings, branding)
        serif: ["Georgia", "Cambria", '"Times New Roman"', "serif"],
        // Modern native Windows display face with full Vietnamese coverage.
        display: ['"Segoe UI Variable Display"', '"Segoe UI Variable"', '"Segoe UI"', "sans-serif"],
      },
    },
  },
  plugins: [],
};
