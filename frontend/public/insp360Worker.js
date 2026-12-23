// Insta360 ONE X2, tripod captures. Unified omnidirectional camera model.
function calibration(bytes) {
  const text = new TextDecoder('latin1').decode(bytes);
  const match = text.match(/2_1\.728590_[\d._-]+_6080_3040_41_\d+/);
  if (!match) throw Error('Se necesita un INSP original de ONE X2 con calibración de 6080 × 3040.');
  const fields = match[0].split('_').slice(1).map(Number);
  const lenses = [fields.slice(0,19), fields.slice(19,38)];
  if (lenses.some(l => l.length !== 19 || l[16] !== 6080 || l[17] !== 3040 || !l.every(Number.isFinite))) throw Error('Calibración INSP incompleta.');
  return lenses;
}

function project(frames, lenses, width, progress) {
  const height = width/2, out = new Uint8ClampedArray(width*height*4);
  const sin = [], cos = [];
  for(let x=0;x<width;x++){
    const a = ((x+0.5)/width-0.5)*2*Math.PI;
    sin.push(Math.sin(a)); cos.push(Math.cos(a));
  }
  const weights = Array.from({length:256},(_,i)=>0.025+Math.exp(-((i-154)**2)/7400));
  const color = [0,0,0];
  function sample(lens, x, y, z, blend, offset){
    const [xi,fx,fy,cx,cy] = lenses[lens];
    const u=x/(xi+z), v=y/(xi+z), r=u*u+v*v;
    const k=1+r*(lenses[lens][11]+r*(lenses[lens][12]+r*lenses[lens][13]));
    const sx=cx+fx*u*k, sy=cy+fy*v*k;
    const ix=Math.floor(sx), iy=Math.floor(sy);
    if(ix<0||ix>=6079||iy<0||iy>=3039) return;
    const j=(iy*6080+ix)*4, dx=sx-ix, dy=sy-iy;
    color.fill(0);
    let sum=0;
    for(const frame of frames){
      const w=weights[(frame[j]+2*frame[j+1]+frame[j+2])>>2];
      sum+=w;
      for(let c=0;c<3;c++){
        const p=j+c;
        color[c]+=w*((1-dy)*((1-dx)*frame[p]+dx*frame[p+4])+dy*((1-dx)*frame[p+24320]+dx*frame[p+24324]));
      }
    }
    for(let c=0;c<3;c++) out[offset+c]+=blend*255*Math.pow(color[c]/sum/255,0.87);
  }
  for(let y=0;y<height;y++){
    const lat=(0.5-(y+0.5)/height)*Math.PI, up=Math.sin(lat), h=Math.cos(lat);
    for(let x=0;x<width;x++){
      const side=sin[x]*h, z=cos[x]*h, i=(y*width+x)*4;
      const t=Math.max(0,Math.min(1,0.5+z/0.04));
      if(t>0) sample(0,-up,-side,z,t,i);
      if(t<1) sample(1,up,-side,-z,1-t,i);
      out[i+3]=255;
    }
    if(y%64===0) progress(Math.round(15+80*y/height));
  }
  return out;
}

function sphericalJpeg(jpeg, width) {
  const height = width/2;
  const xmp = new TextEncoder().encode(`http://ns.adobe.com/xap/1.0/\0<x:xmpmeta xmlns:x="adobe:ns:meta/">
    <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
      <rdf:Description rdf:about="" xmlns:GPano="http://ns.google.com/photos/1.0/panorama/"
        GPano:ProjectionType="equirectangular" GPano:UsePanoramaViewer="True"
        GPano:FullPanoWidthPixels="${width}" GPano:FullPanoHeightPixels="${height}"
        GPano:CroppedAreaImageWidthPixels="${width}" GPano:CroppedAreaImageHeightPixels="${height}"
        GPano:CroppedAreaLeftPixels="0" GPano:CroppedAreaTopPixels="0"/>
    </rdf:RDF></x:xmpmeta>`);
  const size = xmp.length+2;
  return new Blob([new Uint8Array([255,216,255,225,size>>8,size&255]),xmp,jpeg.slice(2)],{type:'image/jpeg'});
}

if (typeof self !== 'undefined') self.onmessage = async ({data:{files}}) => {
  try {
    const input = new OffscreenCanvas(6080,3040);
    const ctx = input.getContext('2d',{willReadFrequently:true});
    const frames = [];
    let lenses;
    for(const file of files) {
      const current = calibration(await file.arrayBuffer());
      if (lenses && JSON.stringify(current)!==JSON.stringify(lenses)) throw Error('Las fotos tienen distinta calibración.');
      lenses = current;
      const bitmap = await createImageBitmap(file.slice(0,file.size,'image/jpeg'),{imageOrientation:'none'});
      try {
        if(bitmap.width!==6080 || bitmap.height!==3040) throw Error('Tamaño INSP incompatible.');
        ctx.drawImage(bitmap,0,0);
        frames.push(ctx.getImageData(0,0,6080,3040).data);
      } finally { bitmap.close(); }
    }
    input.width=1;
    const width=5760;
    const pixels=project(frames,lenses,width,pct=>self.postMessage({type:'progress',pct}));
    const output=new OffscreenCanvas(width,width/2);
    output.getContext('2d').putImageData(new ImageData(pixels,width,width/2),0,0);
    const jpeg=await output.convertToBlob({type:'image/jpeg',quality:0.96});
    if(jpeg.type!=='image/jpeg') throw Error('El navegador no permite exportar JPG.');
    self.postMessage({type:'done',blob:sphericalJpeg(jpeg,width)});
  } catch(error) {
    self.postMessage({type:'error',message:error.message});
  }
};
