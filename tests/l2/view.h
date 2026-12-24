// Where the design keeps its book.  Only view.cpp knows the layout of the simulation model, so l2.cpp is compiled once for all faults of mutants.py.
// A row is 2 * stock + side (0 bid, 1 ask).  Order counts are {exactly one, count modulo 16,384}.
#pragma once
#include "Vmdp_itch_book.h"

struct View {
    const QData* shares[16];         // [row][level], the level RAM
    const SData* orders[16];
    const QData* occupied;           // [row], one bit per level
    const SData* best_vld[4];        // the four cached levels, best first: one bit per row,
    const CData* best_lvl[4];        // [row],
    const QData* best_shares[3];     // the first three with their sizes
    const SData* best_orders[3];
    const IData* best_total;         // [stock], best bid size + best ask size, 24 bits
};
View view(const Vmdp_itch_book& d);
