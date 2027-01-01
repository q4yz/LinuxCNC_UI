// Every UI setting is defined in this folder and imported here, so all
// settings exist (and appear in the Settings view) from app start — not
// only once the component that reads them happens to load.
//
// ``main.ts`` imports this module before mounting the app.
import "./appearance";
import "./assistant";
import "./layout";
import "./machine";
import "./probing";
import "./slicer";
import "./smart";
import "./units";
import "./viewer";

export {};
