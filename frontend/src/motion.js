// prefers-reduced-motion for script-driven scrolls (CSS scroll-behavior does not cover scrollBy({behavior})).
const mq = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null;
/** 'auto' when the user asked for less motion, else 'smooth'. One property read per call. */
export const smooth = () => (mq?.matches ? 'auto' : 'smooth');
