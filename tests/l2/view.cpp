#include "view.h"

#include "Vmdp_itch_book___024root.h"

#define B(name) d.rootp->mdp_itch_book__DOT__##name
#define RAM(i, name) &d.rootp->mdp_itch_book__DOT__g_bank__BRA__##i##__KET____DOT__##name[0]
#define ROWS(name) {RAM(0, name), RAM(1, name), RAM(2, name), RAM(3, name), RAM(4, name), RAM(5, name), RAM(6, name), RAM(7, name), \
                    RAM(8, name), RAM(9, name), RAM(10, name), RAM(11, name), RAM(12, name), RAM(13, name), RAM(14, name), RAM(15, name)}

View view(const Vmdp_itch_book& d) {
    return {ROWS(mem), ROWS(cmem), &B(mask)[0],
            {&B(c1_vld), &B(c2_vld), &B(c3_vld), &B(c4_vld)}, {&B(c1_lvl)[0], &B(c2_lvl)[0], &B(c3_lvl)[0], &B(c4_lvl)[0]},
            {&B(c1_sz)[0], &B(c2_sz)[0], &B(c3_sz)[0]}, {&B(c1_ct)[0], &B(c2_ct)[0], &B(c3_ct)[0]}, &B(c_tot)[0]};
}
