/** Design tokens: see the "Design direction" section of the adoption notes. */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        paper: '#F6F7F5',
        ink: '#1B2230',
        muted: '#5E6875',
        rule: '#D5DAD8',
        route: { DEFAULT: '#0F5A66', dark: '#0B4650', tint: '#E6F0F1' },
        caution: { DEFAULT: '#9A5B00', tint: '#FBF3E4' },
        danger: { DEFAULT: '#A4262C', tint: '#FBECEC' },
        success: { DEFAULT: '#1D6B3F', tint: '#E7F2EA' }, // done: booked, changed, cancelled as asked
      },
      fontFamily: { sans: ['"Instrument Sans Variable"', 'system-ui', 'sans-serif'] },
      fontSize: { xs: ['13px', '18px'], sm: ['15px', '22px'], lg: ['18px', '24px'], xl: ['28px', '32px'] },
    },
  },
  plugins: [],
};
