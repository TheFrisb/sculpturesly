import { account } from "./components/account.js";
import { arrive } from "./components/arrive.js";
import { buyBar } from "./components/buy-bar.js";
import { cart } from "./components/cart.js";
import { checkout } from "./components/checkout.js";
import { choose } from "./components/choose.js";
import { consent } from "./components/consent.js";
import { consentSwitches } from "./components/consent-switches.js";
import { contact } from "./components/contact.js";
import { contents } from "./components/contents.js";
import { country } from "./components/country.js";
import { deadline } from "./components/deadline.js";
import { disclose } from "./components/disclose.js";
import { failure } from "./components/failure.js";
import { filters } from "./components/filters.js";
import { fold } from "./components/fold.js";
import { header } from "./components/header.js";
import { hero } from "./components/hero.js";
import { human } from "./components/human.js";
import { menu } from "./components/menu.js";
import { pageContents } from "./components/page-contents.js";
import { passwordToggle } from "./components/password.js";
import { payment, paymentResume } from "./components/payment.js";
import { picker } from "./components/picker.js";
import { pictures } from "./components/pictures.js";
import { reveal } from "./components/reveal.js";
import {
  savedLink,
  savedLists,
  saveButton,
  savedRow,
  viewedPiece,
} from "./components/saved.js";
import { search } from "./components/search.js";
import { slider } from "./components/slider.js";
import { story } from "./components/story.js";
import { unfold } from "./components/unfold.js";
import { validate } from "./components/validate.js";
import { viewer } from "./components/viewer.js";
import { reportEvents } from "./core/analytics.js";
import { mount, register } from "./core/mount.js";
import { reportConversions } from "./core/pixels.js";
import { keepPlace } from "./core/place.js";

register("[data-header]", header);
register("[data-header]", menu);
register("[data-reveal]", reveal);
register("[data-hero]", hero);
register("[data-choose]", choose);
register("[data-picker]", picker);
register("[data-filters]", filters);
register("[data-pictures]", pictures);
register("[data-slider]", slider);
register("[data-viewer]", viewer);
register("[data-save]", saveButton);
register("[data-saved-link]", savedLink);
register("[data-saved-row]", savedRow);
register("[data-saved-lists]", savedLists);
register("[data-viewed]", viewedPiece);
register("[data-buy-bar]", buyBar);
register("[data-password-toggle]", passwordToggle);
register("[data-contents]", contents);
register("[data-page-contents]", pageContents);
register("[data-fold]", fold);
register("[data-unfold]", unfold);
register("[data-deadline]", deadline);
register("[data-arrive]", arrive);
register("[data-story]", story);
register("[data-cart]", cart);
register("[data-country]", country);
register("[data-validate]", validate);
register("[data-payment]", payment);
register("[data-payment-resume]", paymentResume);
register("form[data-human]", human);
register("[data-checkout]", checkout);
register("[data-account]", account);
register("[data-contact]", contact);
register("[data-discloses]", disclose);
register("[data-search]", search);
register("[data-consent]", consent);
register("[data-consent-switches]", consentSwitches);
register("[data-request-failure]", failure);

reportEvents();
reportConversions();
keepPlace();
mount();
window.htmx.onLoad(mount);
