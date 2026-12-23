// Theme foundations (see #251): amber, violet and red mean something,
// so none of them is the brand color — primary stays blue. Neutral is
// slate for its cooler, lower-chroma grays.
export default defineAppConfig({
  ui: {
    colors: {
      primary: 'blue',
      secondary: 'violet',
      success: 'green',
      info: 'sky',
      warning: 'amber',
      error: 'red',
      neutral: 'slate',
    },
  },
})
