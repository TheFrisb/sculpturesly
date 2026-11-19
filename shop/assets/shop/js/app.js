import { account } from "./components/account.js";
import { autofocus } from "./components/autofocus.js";
import { buyBar } from "./components/buy-bar.js";
import { cart } from "./components/cart.js";
import { checkout } from "./components/checkout.js";
import { contents } from "./components/contents.js";
import { filters } from "./components/filters.js";
import { header } from "./components/header.js";
import { menu } from "./components/menu.js";
import { passwordToggle } from "./components/password.js";
import { print } from "./components/print.js";
import { reveal } from "./components/reveal.js";
import { rooms } from "./components/rooms.js";
import { validate } from "./components/validate.js";
import { viewer } from "./components/viewer.js";
import { mount, register } from "./core/mount.js";
import { search } from "./mocks/search.js";

register("[data-autofocus]", autofocus);
register("[data-header]", header);
register("[data-header]", menu);
register("[data-reveal]", reveal);
register("[data-rooms]", rooms);
register("[data-filters]", filters);
register("[data-viewer]", viewer);
register("[data-buy-bar]", buyBar);
register("[data-password-toggle]", passwordToggle);
register("[data-contents]", contents);
register("[data-print]", print);
register("[data-cart]", cart);
register("[data-validate]", validate);
register("[data-checkout]", checkout);
register("[data-account]", account);

register("[data-search]", search);

mount();
window.htmx.onLoad(mount);
