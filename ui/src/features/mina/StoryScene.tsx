import type { ReactNode } from "react";

/**
 * Flat illustrated backdrops for Mina's story, one per chapter and route. `back` sits behind
 * her and `front` (a table top or railing) covers where her portrait ends, so she is in the
 * place rather than pasted over it. The middle third stays calm: that is where she sits.
 */
type Scene = { back: ReactNode; front: ReactNode };
type Point = [number, number];

const W = 900;
const H = 360;
const INK = "#181539";

const Box = ({ x, y, w, h, fill, r = 0 }: { x: number; y: number; w: number; h: number; fill: string; r?: number }) =>
  <rect x={x} y={y} width={w} height={h} rx={r} fill={fill} />;
const Dots = ({ at, r, fill }: { at: Point[]; r: number; fill: string }) =>
  <g fill={fill}>{at.map(([x, y]) => <circle key={`${x}-${y}`} cx={x} cy={y} r={r} />)}</g>;

const Table = ({ top, edge, children }: { top: string; edge: string; children?: ReactNode }) => <>
  <Box x={0} y={318} w={W} h={12} fill={top} />
  <Box x={0} y={330} w={W} h={30} fill={edge} />
  {children}
</>;
const Mug = ({ x, fill }: { x: number; fill: string }) => <g>
  <path d={`M${x + 30} 296 q15 0 13 10 q-2 9 -14 8`} fill="none" stroke={fill} strokeWidth="5" />
  <path d={`M${x} 290 h32 l-3 26 q-1 4 -5 4 h-16 q-4 0 -5 -4 z`} fill={fill} />
  <ellipse cx={x + 16} cy={290} rx={16} ry={3.5} fill="#5b3a2e" />
</g>;
const OpenBook = ({ x }: { x: number }) => <g>
  <path d={`M${x} 316 q26 -13 52 0 q26 -13 52 0 v5 h-104 z`} fill="#fff8ea" />
  <path d={`M${x + 52} 316 v5 M${x + 12} 313 q15 -5 30 0 M${x + 62} 313 q15 -5 30 0`} stroke="#c9b99b" strokeWidth="2" fill="none" />
</g>;
const Plant = ({ x, y, pot = "#d9765b" }: { x: number; y: number; pot?: string }) => <g>
  <g fill="#4f9d76">
    <ellipse cx={x - 14} cy={y - 26} rx={9} ry={24} transform={`rotate(-28 ${x - 14} ${y - 26})`} />
    <ellipse cx={x + 14} cy={y - 26} rx={9} ry={24} transform={`rotate(28 ${x + 14} ${y - 26})`} />
  </g>
  <ellipse cx={x} cy={y - 34} rx={9} ry={28} fill="#65b98b" />
  <path d={`M${x - 18} ${y - 10} h36 l-5 30 h-26 z`} fill={pot} />
</g>;
const Books = ({ x, y }: { x: number; y: number }) => <g>
  {([["#e2685f", 16, 50], ["#f2c069", 12, 44], ["#5f8fd0", 18, 54], ["#6fb58d", 13, 46], ["#a883cf", 16, 50]] as const)
    .map(([fill, w, h], i, all) => {
      const left = x + all.slice(0, i).reduce((sum, book) => sum + book[1] + 2, 0);
      return <Box key={fill} x={left} y={y - h} w={w} h={h} fill={fill} r={2} />;
    })}
</g>;
const Cloud = ({ x, y, fill = "#ffffff" }: { x: number; y: number; fill?: string }) => <g fill={fill}>
  <circle cx={x} cy={y} r={17} /><circle cx={x + 24} cy={y - 9} r={23} /><circle cx={x + 50} cy={y} r={16} />
  <Box x={x - 6} y={y} w={62} h={17} fill={fill} r={8} />
</g>;
const Rain = ({ x, y, w, h }: { x: number; y: number; w: number; h: number }) => <g stroke="#a9c1e6" strokeWidth="2.5" strokeLinecap="round" opacity=".75">
  {Array.from({ length: 16 }, (_, i) => {
    const left = x + 14 + ((i * 47) % (w - 26));
    const top = y + 10 + ((i * 61) % (h - 32));
    return <path key={i} d={`M${left} ${top} l-4 14`} />;
  })}
</g>;
const Lights = ({ y, colours }: { y: number; colours: string[] }) => <g>
  <path d={`M0 ${y} Q112 ${y + 44} 225 ${y} T450 ${y} T675 ${y} T900 ${y}`} fill="none" stroke={INK} strokeWidth="3" />
  {Array.from({ length: 16 }, (_, i) => {
    const x = 28 + i * 56;
    const phase = (x % 450) / 225;
    const drop = Math.sin((phase % 1) * Math.PI) * 22 * (phase < 1 ? 1 : -1);
    return <circle key={x} cx={x} cy={y + drop + 8} r={7} fill={colours[i % colours.length]} />;
  })}
</g>;

function desk(night: boolean): Scene {
  const wall = night ? "#39375f" : "#f7dfc0";
  const frame = night ? "#6b5b8a" : "#fffaf0";
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill={wall} />
      <Box x={0} y={236} w={W} h={124} fill={night ? "#2f2d52" : "#eccba4"} />
      <Box x={176} y={42} w={172} h={176} fill={frame} r={8} />
      <Box x={186} y={52} w={152} h={156} fill={night ? "#1f2a52" : "#a9dcf2"} />
      {night ? <>
        <path d="M186 178 h26 v-24 h30 v34 h34 v-46 h30 v36 h32 v30 h-152 z" fill="#2c3a6b" />
        <Dots at={[[198, 188], [226, 168], [288, 154], [288, 176], [322, 190]]} r={3.5} fill="#ffd98a" />
        <Rain x={186} y={52} w={152} h={156} />
      </> : <>
        <circle cx={304} cy={86} r={18} fill="#ffe08a" /><Cloud x={208} y={104} />
        <path d="M186 178 q40 -34 80 -8 q34 -26 72 0 v38 h-152 z" fill="#86c79b" />
      </>}
      <path d="M262 52 v156 M186 130 h152" stroke={frame} strokeWidth="7" />
      <Box x={562} y={128} w={190} h={11} fill={night ? "#7a5a55" : "#b97f56"} r={3} />
      <Books x={576} y={128} /><Plant x={712} y={108} />
    </>,
    front: <Table top={night ? "#8a5f4d" : "#c98f62"} edge={night ? "#6d483d" : "#ac744b"}>
      {night && <path d="M640 232 L572 318 H744 L704 232 z" fill="#ffd98a" opacity=".28" />}
      <path d="M676 316 V262 L672 234" fill="none" stroke={INK} strokeWidth="6" strokeLinecap="round" />
      <path d="M638 236 l14 -30 h40 l14 30 z" fill="#e5645f" /><Box x={654} y={312} w={44} h={7} fill={INK} r={3} />
      <OpenBook x={206} /><Mug x={582} fill="#7fa6e0" />
    </Table>,
  };
}

function cafe(rain: boolean): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill={rain ? "#5f8a8b" : "#f3cfae"} />
      <Box x={0} y={228} w={W} h={132} fill={rain ? "#4b6f72" : "#d99f78"} />
      <Box x={166} y={56} w={196} h={150} fill="#fff4e2" r={10} />
      <Box x={176} y={66} w={176} h={130} fill={rain ? "#8fa9c4" : "#bfe6f3"} />
      <path d="M176 196 v-44 h34 v-26 h40 v40 h30 v-54 h38 v36 h34 v48 z" fill={rain ? "#6f88a8" : "#93c4b0"} />
      {rain ? <Rain x={176} y={66} w={176} h={130} /> : <circle cx={206} cy={96} r={16} fill="#ffe08a" />}
      <path d="M264 66 v130" stroke="#fff4e2" strokeWidth="7" />
      <path d="M156 40 h216 v18 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 q-13.5 16 -27 0 z" fill="#e2685f" />
      <Box x={574} y={58} w={150} h={88} fill="#5b4038" r={6} /><Box x={581} y={65} w={136} h={74} fill="#2f4a46" r={3} />
      <path d="M594 84 h46 M594 100 h62 M594 116 h38" stroke="#e9f1dc" strokeWidth="4" strokeLinecap="round" />
      <path d="M676 98 h26 l-3 20 h-20 z M702 102 q9 1 7 7 q-1 5 -8 4" fill="none" stroke="#f2c069" strokeWidth="4" />
      <Box x={564} y={196} w={180} h={9} fill="#8a5a43" r={3} />
      <g fill="#fff4e2"><Box x={582} y={172} w={22} h={24} fill="#fff4e2" r={3} /><Box x={612} y={172} w={22} h={24} fill="#f2c069" r={3} /><Box x={642} y={166} w={18} h={30} fill="#e2685f" r={3} /></g>
      <Plant x={706} y={178} pot="#fff4e2" />
      {[402, 498].map(x => <g key={x}><path d={`M${x} 0 v26`} stroke={INK} strokeWidth="4" /><path d={`M${x - 24} 46 q24 -42 48 0 z`} fill="#f2c069" /><circle cx={x} cy={48} r={7} fill="#fff6d8" /></g>)}
    </>,
    front: <Table top="#9c6448" edge="#7f4f39">
      <Mug x={272} fill="#ffffff" />
      <path d="M284 280 q-6 -9 0 -17 M296 280 q-6 -9 0 -17" stroke="#ffffff" strokeWidth="3" fill="none" strokeLinecap="round" opacity=".8" />
      <ellipse cx={624} cy={316} rx={46} ry={6} fill="#fff8ea" />
      <path d="M588 312 q36 -46 72 0 q-14 -12 -24 -2 q-12 -12 -24 0 q-10 -10 -24 2 z" fill="#e6a558" />
      <path d="M608 296 q8 6 6 14 M626 292 q3 8 0 18 M642 298 q-6 5 -5 12" stroke="#bd7b36" strokeWidth="3" fill="none" />
    </Table>,
  };
}

function park(): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill="#aee0f5" />
      <circle cx={690} cy={66} r={28} fill="#ffe08a" />
      <Cloud x={228} y={74} /><Cloud x={560} y={104} fill="#e9f7fd" /><Cloud x={44} y={120} fill="#e9f7fd" />
      <path d="M0 214 q150 -66 300 -14 q160 -62 330 0 q140 -46 270 6 v154 h-900 z" fill="#93d0a0" />
      <path d="M0 252 q220 -40 450 -6 q230 -36 450 6 v108 h-900 z" fill="#74bd85" />
      <Box x={222} y={164} w={22} h={104} fill="#8a5a43" r={5} />
      <g fill="#4f9d76"><circle cx={196} cy={140} r={42} /><circle cx={272} cy={140} r={42} /><circle cx={234} cy={102} r={48} /></g>
      <g fill="#65b98b"><circle cx={216} cy={112} r={24} /><circle cx={262} cy={124} r={18} /></g>
      <Box x={700} y={196} w={15} h={64} fill="#8a5a43" r={4} />
      <g fill="#4f9d76"><circle cx={686} cy={176} r={28} /><circle cx={728} cy={178} r={28} /><circle cx={707} cy={150} r={31} /></g>
      <Dots at={[[320, 286], [584, 278], [628, 296], [160, 296], [780, 288]]} r={5} fill="#fff4b8" />
      <Dots at={[[342, 298], [604, 292], [186, 282], [752, 300]]} r={5} fill="#ff9fb0" />
    </>,
    front: <>
      <Box x={0} y={316} w={W} h={44} fill="#f6ede0" />
      <g fill="#e2685f">{Array.from({ length: 13 }, (_, i) => <Box key={i} x={i * 72 + 10} y={316} w={30} h={44} fill="#e2685f" />)}</g>
      <Box x={0} y={332} w={W} h={12} fill="#c9504a" />
      <path d="M230 288 q42 -52 84 0" fill="none" stroke="#8a5a43" strokeWidth="6" />
      <path d="M222 286 h100 l-8 34 h-84 z" fill="#c98f62" /><path d="M224 298 h96 M227 309 h90" stroke="#a36c44" strokeWidth="3" />
      <path d="M590 318 a40 40 0 0 1 80 0 z" fill="#4f9d76" /><path d="M597 318 a33 33 0 0 1 66 0 z" fill="#f0676a" />
      <Dots at={[[616, 308], [630, 300], [644, 308]]} r={2.6} fill={INK} />
    </>,
  };
}

function hallway(): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill="#dcebf3" />
      <Box x={0} y={0} w={W} h={26} fill="#c5dae6" />
      <Box x={0} y={256} w={W} h={104} fill="#e9d6b8" /><Box x={0} y={248} w={W} h={9} fill="#a9c2d1" />
      {[118, 246].map(x => <g key={x}>
        <Box x={x} y={52} w={104} h={142} fill="#ffffff" r={5} /><Box x={x + 8} y={60} w={88} h={126} fill="#a9dcf2" />
        <path d={`M${x + 8} 160 q22 -20 44 -4 q22 -18 44 2 v28 h-88 z`} fill="#8ccb9f" />
        <path d={`M${x + 52} 60 v126`} stroke="#ffffff" strokeWidth="6" />
        <path d={`M${x + 8} 60 h28 l-28 44 z`} fill="#fff6d8" opacity=".85" />
        <path d={`M${x + 14} 256 h92 l34 104 h-98 z`} fill="#fff0cc" opacity=".75" />
      </g>)}
      <Box x={582} y={60} w={108} h={196} fill="#a9704c" r={4} /><Box x={590} y={68} w={92} h={188} fill="#c98f62" />
      <Box x={606} y={84} w={60} h={62} fill="#e9f5fa" r={3} /><path d="M636 84 v62" stroke="#a9704c" strokeWidth="4" />
      <circle cx={670} cy={170} r={5} fill="#f2c069" />
      <circle cx={740} cy={92} r={27} fill="#ffffff" stroke="#5a7487" strokeWidth="6" />
      <path d="M740 92 v-15 M740 92 l11 7" stroke={INK} strokeWidth="4" strokeLinecap="round" />
      <Box x={714} y={140} w={56} h={70} fill="#d7a878" r={3} />
      <Box x={720} y={147} w={20} h={26} fill="#ffffff" /><Box x={745} y={151} w={18} h={20} fill="#ffe08a" /><Box x={724} y={180} w={36} h={22} fill="#f7b5b0" />
    </>,
    front: <Table top="#e0ae7c" edge="#c08b5b">
      <Box x={222} y={308} w={92} h={10} fill="#5f8fd0" r={2} /><Box x={230} y={298} w={80} h={10} fill="#f2c069" r={2} /><Box x={226} y={288} w={84} h={10} fill="#e2685f" r={2} />
      <Box x={590} y={312} w={86} h={7} fill="#ffffff" /><path d="M600 306 l58 -9 3 7 -58 9 z" fill="#f2c069" /><path d="M658 297 l12 1 -9 6 z" fill={INK} />
      <Box x={688} y={282} w={24} h={37} fill="#9fd6e8" r={6} /><Box x={692} y={274} w={16} h={9} fill="#5f8fd0" r={2} />
    </Table>,
  };
}

function movie(): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill="#33305a" /><Box x={0} y={250} w={W} h={110} fill="#28264a" />
      <Lights y={24} colours={["#ffd98a", "#ff9fb0", "#9fd6e8"]} />
      <Box x={150} y={84} w={214} h={132} fill={INK} r={8} /><Box x={159} y={93} w={196} h={114} fill="#f3b38a" />
      <circle cx={260} cy={158} r={24} fill="#ffe6a8" />
      <path d="M159 172 q50 -28 98 -4 q50 -26 98 2 v37 h-196 z" fill="#8b5f86" /><path d="M159 188 q98 -20 196 0 v19 h-196 z" fill="#5f4470" />
      <Box x={226} y={216} w={62} h={9} fill={INK} /><Box x={140} y={225} w={236} h={27} fill="#8a5f4d" r={4} />
      <Box x={572} y={78} w={58} h={78} fill="#e2685f" r={3} /><circle cx={601} cy={108} r={15} fill="#ffe6a8" /><path d="M582 140 h38" stroke="#fff4e2" strokeWidth="5" />
      <Box x={646} y={78} w={58} h={78} fill="#5f8fd0" r={3} /><path d="M656 134 l19 -36 19 36 z" fill="#fff4e2" />
      <path d="M722 252 V158" stroke="#c9b6e0" strokeWidth="5" /><path d="M694 162 l12 -40 h32 l12 40 z" fill="#ffd98a" />
      <path d="M320 360 v-74 q0 -30 30 -30 h200 q30 0 30 30 v74 z" fill="#a3567a" />
      <path d="M450 258 v102" stroke="#8b4467" strokeWidth="4" />
    </>,
    front: <Table top="#7c5561" edge="#5f3f4d">
      <Dots at={[[238, 270], [254, 262], [270, 266], [286, 262], [300, 271], [262, 276], [280, 275]]} r={11} fill="#fff1c4" />
      <path d="M226 274 h86 l-10 45 h-66 z" fill="#ffffff" />
      <path d="M242 274 h14 l2 45 h-11 z M270 274 h14 l-2 45 h-10 z M298 274 h14 l-10 45 h-8 z" fill="#e2685f" />
      <path d="M598 276 h38 l-5 43 h-28 z" fill="#5f8fd0" /><Box x={594} y={270} w={46} h={8} fill="#ffffff" r={3} /><path d="M620 270 l8 -26" stroke="#ff9fb0" strokeWidth="5" strokeLinecap="round" />
      <Box x={660} y={309} w={56} h={10} fill={INK} r={4} />
    </Table>,
  };
}

const Lantern = ({ x, y, fill }: { x: number; y: number; fill: string }) => <g>
  <path d={`M${x} ${y - 32} v12 M${x} ${y + 24} v14`} stroke="#f2c069" strokeWidth="4" />
  <ellipse cx={x} cy={y} rx={24} ry={21} fill={fill} />
  <path d={`M${x} ${y - 21} v42 M${x - 12} ${y - 18} q-9 18 0 36 M${x + 12} ${y - 18} q9 18 0 36`} stroke="#ffffff" strokeWidth="2" opacity=".45" fill="none" />
  <Box x={x - 10} y={y - 24} w={20} h={6} fill="#f2c069" r={2} /><Box x={x - 10} y={y + 18} w={20} h={6} fill="#f2c069" r={2} />
</g>;
const Stall = ({ x, awning }: { x: number; awning: string }) => <g>
  <Box x={x + 8} y={168} w={8} h={120} fill="#7a4f42" /><Box x={x + 164} y={168} w={8} h={120} fill="#7a4f42" />
  <Box x={x + 14} y={176} w={152} h={62} fill="#ffcf83" /><Box x={x + 4} y={236} w={172} h={60} fill="#96604a" />
  {[0, 1, 2, 3, 4, 5].map(i => <path key={i} d={`M${x + i * 30} 146 h30 v24 q-15 15 -30 0 z`} fill={i % 2 ? "#fff4e2" : awning} />)}
  <Box x={x - 4} y={138} w={188} h={10} fill={awning} r={4} />
  <Dots at={[[x + 40, 224], [x + 62, 224], [x + 84, 224]]} r={10} fill="#e2685f" /><Dots at={[[x + 112, 224], [x + 134, 224]]} r={10} fill="#7fb98f" />
</g>;
function festival(): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill="#2b2a58" />
      <path d="M0 216 v-74 h56 v-32 h70 v52 h66 v-76 h76 v50 h66 v30 h236 v-54 h72 v36 h62 v-66 h78 v52 h60 v-22 h58 v104 z" fill="#3a3870" />
      <Dots at={[[84, 130], [104, 130], [84, 152], [214, 108], [240, 108], [596, 124], [724, 104], [746, 104], [746, 128]]} r={4} fill="#ffd98a" />
      <Box x={0} y={250} w={W} h={110} fill="#4a4378" />
      <Stall x={148} awning="#e2685f" /><Stall x={572} awning="#4f9d9a" />
      <path d="M0 34 Q225 84 450 40 T900 34" stroke={INK} strokeWidth="3" fill="none" />
      <Lantern x={176} y={96} fill="#f0605a" /><Lantern x={286} y={98} fill="#f59a4a" />
      <Lantern x={598} y={66} fill="#f59a4a" /><Lantern x={712} y={64} fill="#f0605a" /><Lantern x={62} y={78} fill="#f59a4a" /><Lantern x={832} y={68} fill="#f59a4a" />
    </>,
    front: <Table top="#b5654d" edge="#934c3a">
      <path d="M236 318 V262" stroke="#e8c79a" strokeWidth="5" /><circle cx={236} cy={264} r={19} fill="#ffb3c4" /><circle cx={230} cy={256} r={7} fill="#ffd3dd" />
      <path d="M278 318 V270" stroke="#e8c79a" strokeWidth="5" /><Dots at={[[278, 298], [278, 280], [278, 262]]} r={11} fill="#e2685f" />
      <path d="M588 286 h62 l-8 33 h-46 z" fill="#fff4e2" /><Dots at={[[604, 284], [620, 278], [636, 284]]} r={11} fill="#e6a558" />
      <Lantern x={694} y={288} fill="#f0605a" />
    </Table>,
  };
}

function rooftop(night: boolean): Scene {
  return {
    back: <>
      <Box x={0} y={0} w={W} h={H} fill={night ? "#1b1f4b" : "#6d5fa8"} />
      {!night && <>
        <path d="M0 96 q225 -18 450 0 t450 0 v264 h-900 z" fill="#a874ae" />
        <path d="M0 158 q225 -18 450 0 t450 0 v202 h-900 z" fill="#e58f8f" />
        <path d="M0 208 q225 -16 450 0 t450 0 v152 h-900 z" fill="#f8bf86" />
        <circle cx={262} cy={204} r={36} fill="#ffe6a8" />
      </>}
      {night && <>
        <circle cx={676} cy={82} r={34} fill="#fff1c4" /><circle cx={690} cy={74} r={30} fill="#1b1f4b" />
        <path d="M196 70 L238 96 L286 84 L318 118 L292 152" stroke="#9fb1ef" strokeWidth="2" fill="none" />
        <Dots at={[[196, 70], [238, 96], [286, 84], [318, 118], [292, 152]]} r={5} fill="#fff6d8" />
      </>}
      <Dots at={[[70, 44], [130, 104], [352, 34], [420, 22], [540, 40], [592, 122], [760, 128], [800, 48], [850, 104], [158, 150], [744, 28]]} r={night ? 3 : 2} fill="#fff6d8" />
      <path d="M0 284 v-52 h50 v-30 h46 v50 h44 v-78 h56 v52 h48 v-28 h60 v44 h284 v-60 h54 v-32 h42 v66 h48 v-38 h58 v54 h50 v-26 h60 v132 h-900 z" fill={night ? "#2c3168" : "#5a4a86"} />
      <Dots at={[[72, 222], [162, 196], [180, 196], [162, 216], [272, 218], [606, 212], [656, 180], [656, 200], [760, 218], [782, 218], [860, 244]]} r={4} fill="#ffd98a" />
      <Box x={0} y={284} w={W} h={76} fill={night ? "#3b3f74" : "#8a6d97"} />
    </>,
    front: <>
      <Box x={0} y={312} w={W} h={48} fill={night ? "#3b3f74" : "#8a6d97"} />
      {Array.from({ length: 16 }, (_, i) => <Box key={i} x={i * 60 - 3} y={312} w={7} h={48} fill={night ? "#7d86c4" : "#5c4a78"} />)}
      <Box x={0} y={306} w={W} h={13} fill={night ? "#a4adea" : "#79639b"} r={4} />
      <Plant x={242} y={286} /><Mug x={606} fill={night ? "#f2c069" : "#ffffff"} />
    </>,
  };
}

const SCENES: Record<string, Record<"friendship" | "romance", () => Scene>> = {
  desk: { friendship: () => desk(false), romance: () => desk(true) },
  cafe: { friendship: () => cafe(true), romance: () => cafe(false) },
  picnic: { friendship: park, romance: movie },
  exam_cheer: { friendship: hallway, romance: festival },
  rooftop: { friendship: () => rooftop(false), romance: () => rooftop(true) },
};

/** The chapter's picture with `children` (Mina) between the backdrop and the table. */
export function StoryScene({ sceneId, route, children }: {
  sceneId: string; route: "friendship" | "romance"; children: ReactNode;
}) {
  const scene = (SCENES[sceneId] ?? SCENES.desk)[route]();
  const layer = (part: "back" | "front") => (
    <svg className="mina-story-scenery" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMax slice"
      aria-hidden="true" focusable="false">{scene[part]}</svg>
  );
  return <div className="mina-story-picture" data-scene={sceneId}>{layer("back")}{children}{layer("front")}</div>;
}
