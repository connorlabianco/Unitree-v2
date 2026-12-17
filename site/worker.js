'use strict';
/* Runs the schedule-risk simulation off the main thread so the page stays responsive. */
importScripts('engine.js');
let data = null;
self.onmessage = async (e) => {
  const {majorId, completed, options} = e.data;
  try {
    data = data || Engine.load(await (await fetch('data/planner.json')).json());
    const result = Engine.simulate(data, majorId, new Set(completed), {...options, onProgress: (p) => self.postMessage({progress: p})});
    self.postMessage({result});
  } catch (err) {
    self.postMessage({error: err.message});
  }
};
