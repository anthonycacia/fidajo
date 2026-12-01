/**
 * Demo prepare page entry — CSP forbids inline modules, so chrome + prepare
 * both boot from this external file.
 */
import { mountSiteChrome } from "./notify.js";
import "/lib/prepare.js";

mountSiteChrome();
