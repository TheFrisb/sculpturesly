import { comparison } from "./comparison.js";
import { gap } from "./gap.js";
import { photo } from "./photo.js";
import { pictures } from "./pictures.js";
import { pieceRow } from "./row.js";

export const createViews = (desk) => ({
  comparison: comparison(desk),
  gap: gap(desk),
  photo: photo(desk),
  pictures: pictures(desk),
  pieceRow: pieceRow(desk),
});
