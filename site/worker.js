'use strict';
/* Runs the schedule-risk simulation off the main thread so the page stays responsive. */
importScripts('engine.js', 'degree.js');
let data = null;
self.onmessage = async (e) => {
  try {
    const get = async (f) => (await fetch(`data/${f}.json`)).json();
    data = data || Degree.load(Engine.load(await get('planner')), await get('degrees'), await get('schedule').catch(() => null));
    const result = Degree.simulate(data, e.data.profile, {samples: e.data.samples, onProgress: (p) => self.postMessage({progress: p})});
    self.postMessage({result});
  } catch (err) {
    self.postMessage({error: err.message});
  }
};
