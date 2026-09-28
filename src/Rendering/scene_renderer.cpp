#include "scene_renderer.hpp"
#include "renderer.hpp"
#include "model_asset.hpp"
#include "texture.hpp"
#include "Game/model_catalog.hpp"
#include "Game/world.hpp"
#include "Game/terrain.hpp"
#include <glad/glad.h>
#include <map>
#include <tuple>
#include <limits>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <glm/gtc/matrix_transform.hpp>

std::vector<SceneRenderer::Model::Surface> SceneRenderer::loadSurfaces(const ModelAsset& asset)
{
    std::map<int,const Texture*> textures;
    auto texture=[&](int image)->const Texture* {
        if(image<0) return nullptr;
        auto known=textures.find(image);
        if(known!=textures.end()) return known->second;
        const auto& data=asset.image(size_t(image));
        m_textures.push_back(std::make_unique<Texture>(data.pixels.data(),data.width,data.height,data.channels));
        return textures[image]=m_textures.back().get();
    };
    std::vector<Model::Surface> surfaces;
    for(size_t s=0;s<asset.surfaceCount();++s) {
        auto vertices=asset.surfaceVertices(s);
        if(vertices.empty()) continue;
        const auto& surface=asset.surface(s);
        Material material;
        material.albedoMap=surface.bakedColor?nullptr:texture(surface.baseColorImage);
        material.normalMap=texture(surface.normalImage);
        material.alphaCutoff=surface.alphaCutoff;
        material.doubleSided=surface.doubleSided;
        surfaces.push_back({std::make_unique<Mesh>(vertices,true),material});
    }
    return surfaces;
}

void SceneRenderer::build(Batch& batch)
{
    struct Data {std::vector<float> vertices;glm::vec3 min{1e9f},max{-1e9f};} data;
    const auto cube=Mesh::cubeVertices();
    auto append=[&](const StaticBox& box) {
        if(box.modelProxy) return;


        auto model=Mesh::boxMatrix(box.center,box.size,box.yaw);
        auto rotation=glm::mat3(glm::rotate(glm::mat4(1),glm::radians(box.yaw),glm::vec3(0,1,0)));
        for(size_t i=0;i<cube.size();i+=8) {
            glm::vec3 p=model*glm::vec4(cube[i],cube[i+1],cube[i+2],1);
            glm::vec3 n=rotation*glm::vec3(cube[i+3],cube[i+4],cube[i+5]);
            data.min=glm::min(data.min,p); data.max=glm::max(data.max,p);
            data.vertices.insert(data.vertices.end(),{p.x,p.y,p.z,n.x,n.y,n.z,cube[i+6],cube[i+7],box.color.r,box.color.g,box.color.b});
        }
    };
    for(const auto* b:batch.boxes) append(*b);

    // Road paint is laid over the terrain rather than resting on it: each
    // rectangle is cut into cells no wider than a metre and every corner takes
    // the terrain's own height, so a crossing at a graded junction follows the
    // camber instead of floating over it.
    const Terrain& terrain=m_world.terrain();
    for(const auto* saved:batch.markings) {
        const auto& marking=*saved;

        const int nx=std::max(1,int(std::ceil(marking.size.x/1.0f))), nz=std::max(1,int(std::ceil(marking.size.y/1.0f)));
        auto corner=[&](int i,int j) {
            const float lx=-marking.size.x*.5f+marking.size.x*float(i)/float(nx);
            const float lz=-marking.size.y*.5f+marking.size.y*float(j)/float(nz);
            const float c=std::cos(glm::radians(marking.yaw)),s=std::sin(glm::radians(marking.yaw));
            glm::vec3 p(marking.center.x+c*lx+s*lz,0,marking.center.y-s*lx+c*lz);
            // Just clear of the surface: enough to win the depth test at range,
            // little enough that it never reads as a kerb.
            p.y=terrain.heightAt(p.x,p.z)+.035f;
            return p;
        };
        for(int j=0;j<nz;++j) for(int i=0;i<nx;++i) {
            const glm::vec3 quad[4]={corner(i,j),corner(i+1,j),corner(i+1,j+1),corner(i,j+1)};
            // Counter-clockwise seen from above, like every other surface here.
            for(int index:{0,2,1,0,3,2}) {
                const glm::vec3 p=quad[index];
                const glm::vec3 n=terrain.normalAt(p.x,p.z);
                data.min=glm::min(data.min,p);data.max=glm::max(data.max,p);
                data.vertices.insert(data.vertices.end(),{p.x,p.y,p.z,n.x,n.y,n.z,0,0,marking.color.r,marking.color.g,marking.color.b});
            }
        }
    }
    batch.mesh=std::make_unique<Mesh>(data.vertices,true);
}

SceneRenderer::SceneRenderer(const World& world) : m_world(world)
{
    std::map<std::tuple<int,int,bool>,size_t> groups;
    auto group=[&](float x,float z,bool facade)->Batch& {
        const auto key=std::make_tuple(int(std::floor(x/128)),int(std::floor(z/128)),facade);
        auto it=groups.find(key);
        if(it==groups.end()) {
            size_t index=m_batches.size(); groups[key]=index;
            Material material; material.facade=facade;
            m_batches.push_back({glm::vec3(0),0,facade?1600.0f:850.0f,material,nullptr,{},{}});
            return m_batches.back();
        }
        return m_batches[it->second];
    };
    for(const auto& box:world.boxes()) if(!box.modelProxy) group(box.center.x,box.center.z,box.facade).boxes.push_back(&box);
    for(const auto& box:world.decorations()) group(box.center.x,box.center.z,box.facade).boxes.push_back(&box);
    for(const auto& marking:world.markings()) group(marking.center.x,marking.center.y,false).markings.push_back(&marking);
    for(auto& batch:m_batches) {
        glm::vec3 low(1e9f),high(-1e9f);
        for(const auto* box:batch.boxes) {
            float r=glm::length(box->size)*.5f;
            low=glm::min(low,box->center-glm::vec3(r)); high=glm::max(high,box->center+glm::vec3(r));
        }
        for(const auto* marking:batch.markings) {
            glm::vec3 center(marking->center.x,world.terrain().heightAt(marking->center.x,marking->center.y),marking->center.y);
            float r=glm::length(marking->size)*.5f+2;
            low=glm::min(low,center-glm::vec3(r)); high=glm::max(high,center+glm::vec3(r));
        }
        batch.center=(low+high)*.5f; batch.radius=glm::length(high-low)*.5f;
    }
    // One entry per model: its geometry once, then every placement of it.
    // Trees first, then the kerbside props, then the manhole cover.
    m_models.resize(TreeModels.size()+PropModels.size()+1+GroundModels.size());
    auto place=[&](size_t model,const glm::vec3& feet,float yaw,float height,const glm::vec3& size) {
        auto matrix=glm::translate(glm::mat4(1),feet)*glm::rotate(glm::mat4(1),glm::radians(yaw),glm::vec3(0,1,0))
                   *glm::scale(glm::mat4(1),glm::vec3(height));
        // Models are normalized to one unit tall, so a placed instance's radius
        // is the model's own proportions scaled to the height it was planted at.
        m_models[model].cells[{int(std::floor(feet.x/128)),int(std::floor(feet.z/128))}].push_back({matrix,feet+glm::vec3(0,height*.5f,0),glm::length(size)*.5f*height});
    };
    for(size_t i=0;i<TreeModels.size();++i) {
        ModelAsset asset("resources/models/trees/"+std::string(TreeModels[i])+".glb",false);
        m_models[i].surfaces=loadSurfaces(asset);
        const auto size=asset.size();
        for(const auto& tree:world.trees())
            if(size_t(tree.model)==i)
                place(i,tree.feet-glm::vec3(0,.12f*tree.height/7.f,0),tree.yaw,tree.height,size);
    }
    for(size_t i=0;i<PropModels.size()+1;++i) {
        const bool manhole=i==PropModels.size();
        const std::string name=manhole?ManholeModel:PropModels[i].name;
        ModelAsset asset("resources/models/props/"+name+".glb",false);
        const size_t model=TreeModels.size()+i;
        m_models[model].surfaces=loadSurfaces(asset);
        // Street furniture stops reading well before the trees behind it do.
        m_models[model].distance=330;
        const auto size=asset.size();
        for(const auto& prop:world.props())
            if((prop.model<0)==manhole && (manhole || size_t(prop.model)==i))
                place(model,prop.feet,prop.yaw,prop.height,size);
    }
    constexpr size_t groundFirst=TreeModels.size()+PropModels.size()+1;
    for(size_t i=0;i<GroundModels.size();++i) {
        ModelAsset asset("resources/models/vegetation/"+std::string(GroundModels[i])+".glb",false);
        m_models[groundFirst+i].surfaces=loadSurfaces(asset);
        m_models[groundFirst+i].distance=i>=6?330:155;
    }
    for(size_t i=0;i<m_models.size();++i)
        if(!m_models[i].cells.empty() || i>=groundFirst) glGenBuffers(1,&m_models[i].buffer);
}

void SceneRenderer::updateGroundCover(const glm::vec3& camera)
{
    constexpr int tile=128;
    constexpr size_t groundFirst=TreeModels.size()+PropModels.size()+1;
    const Terrain& terrain=m_world.terrain();
    const auto home=std::pair{int(std::floor(camera.x/tile)),int(std::floor(camera.z/tile))};
    for(auto it=m_groundCells.begin();it!=m_groundCells.end();) {
        const float dx=(it->first+.5f)*tile-camera.x, dz=(it->second+.5f)*tile-camera.z;
        if(std::hypot(dx,dz)>375) {
            for(size_t i=0;i<GroundModels.size();++i) m_models[groundFirst+i].cells.erase(*it);
            it=m_groundCells.erase(it);
        } else ++it;
    }
    // One deterministic tile per frame avoids a teleport hitch. The fixed
    // 128 m cells are shared with the instance gatherer's spatial index.
    std::vector<std::pair<float,std::pair<int,int>>> wanted;
    for(int z=home.second-2;z<=home.second+2;++z)
    for(int x=home.first-2;x<=home.first+2;++x) {
        const auto cell=std::pair{x,z};
        const float d=std::hypot((x+.5f)*tile-camera.x,(z+.5f)*tile-camera.z);
        if(d<330 && !m_groundCells.count(cell)) wanted.push_back({d,cell});
    }
    if(wanted.empty()) return;
    const auto cell=std::min_element(wanted.begin(),wanted.end())->second;
    m_groundCells.insert(cell);
    auto hash=[](int x,int z) {
        uint32_t value=uint32_t(x)*374761393u+uint32_t(z)*668265263u+731942u;
        value=(value^(value>>13))*1274126177u;
        return float(value^(value>>16))/4294967295.f;
    };
    for(int iz=0;iz<40;++iz) for(int ix=0;ix<40;++ix) {
        const int gx=cell.first*40+ix,gz=cell.second*40+iz;
        const float x=cell.first*tile+(ix+.5f)*3.2f+(hash(gx+11,gz)-.5f)*1.8f;
        const float z=cell.second*tile+(iz+.5f)*3.2f+(hash(gx,gz+37)-.5f)*1.8f;
        if(std::abs(x)>terrain.extent()*.5f-4 || std::abs(z)>terrain.extent()*.5f-4) continue;
        const float h=terrain.heightAt(x,z);
        if(h<4 || h>380) continue;
        const auto normal=terrain.normalAt(x,z);
        if(normal.y<.28f) continue;
        if(terrain.roadCoverageAt(x,z)> .02f ||
           terrain.roadCoverageAt(x+2,z)> .02f || terrain.roadCoverageAt(x-2,z)> .02f ||
           terrain.roadCoverageAt(x,z+2)> .02f || terrain.roadCoverageAt(x,z-2)> .02f) continue;
        if(normal.y<.82f || h>225) {
            const float cluster=.35f+.65f*std::pow(.5f+.5f*std::sin(x*.018f+std::sin(z*.013f)*2.f),2.f);
            const float rockyDensity=(.027f+.08f*std::clamp(.82f-normal.y,0.f,.54f))*cluster;
            if(h<30 || hash(gx+71,gz-63)>rockyDensity) continue;
            const CollisionBox footprint=CollisionBox::fromCenterHalf({x,h+.3f,z},{.45f,.3f,.45f});
            if(m_world.collides(footprint)) continue;
            const size_t kind=6+std::min(2,int(hash(gx-29,gz+19)*3));
            const float height=1.2f+hash(gx+103,gz-5)*2.5f;
            const glm::vec3 feet(x,h-height*.22f,z);
            const auto matrix=glm::translate(glm::mat4(1),feet)
                             *glm::rotate(glm::mat4(1),hash(gx-47,gz+23)*6.2831853f,glm::vec3(0,1,0))
                             *glm::scale(glm::mat4(1),glm::vec3(height));
            m_models[groundFirst+kind].cells[cell].push_back({matrix,feet+glm::vec3(0,height*.5f,0),height});
            continue;
        }
        const bool forest=x<-900 && z<-500 && h>25;
        const float patch=.75f+.25f*std::sin(x*.021f+std::sin(z*.014f)*2.5f)*std::sin(z*.025f);
        float density=(forest?.74f:.43f)*patch;
        density*=1.f-.65f*std::clamp((h-125.f)/100.f,0.f,1.f);
        if(hash(gx+71,gz-63)>density) continue;
        const CollisionBox footprint=CollisionBox::fromCenterHalf({x,h+.18f,z},{.22f,.18f,.22f});
        if(m_world.collides(footprint)) continue;
        const float choice=hash(gx-29,gz+19);
        size_t kind;
        if(forest && choice>.82f) kind=4;
        else if(choice>.975f && h<70) kind=5;
        else if(choice>.91f && h<100) kind=2+int(hash(gx+7,gz+17)*2);
        else kind=choice>.44f?1:0;
        float height=(kind<2?.24f:kind<4?.43f:kind==4?.62f:1.1f)
                     *(.72f+hash(gx+103,gz-5)*.65f);
        glm::vec3 feet(x,h-.025f,z);
        auto matrix=glm::translate(glm::mat4(1),feet)
                   *glm::rotate(glm::mat4(1),hash(gx-47,gz+23)*6.2831853f,glm::vec3(0,1,0))
                   *glm::scale(glm::mat4(1),glm::vec3(height));
        m_models[groundFirst+kind].cells[cell].push_back({matrix,feet+glm::vec3(0,height*.5f,0),height*.9f});
    }
}

size_t SceneRenderer::residentBytes() const
{
    size_t bytes=0;for(const auto& b:m_batches) if(b.mesh) bytes+=size_t(b.mesh->vertexCount())*11*sizeof(float);
    return bytes;
}
size_t SceneRenderer::residentChunks() const
{
    return size_t(std::count_if(m_batches.begin(),m_batches.end(),[](const Batch& b){return bool(b.mesh);}));
}
void SceneRenderer::updateStreaming(Renderer& renderer,const glm::vec3& camera,const glm::vec3& focus)
{
    updateGroundCover(camera);
    std::vector<std::pair<float,size_t>> wanted;
    for(size_t i=0;i<m_batches.size();++i) {
        auto& batch=m_batches[i];
        float d=glm::length(glm::vec2(batch.center.x-camera.x,batch.center.z-camera.z));
        float near=glm::length(glm::vec2(batch.center.x-focus.x,batch.center.z-focus.z));
        if(d>batch.distance+batch.radius+256 && near>320+batch.radius) batch.mesh.reset();
        if(near<280+batch.radius || (d<batch.distance+batch.radius && renderer.visibleSphere(batch.center,batch.radius)))
            wanted.push_back({std::min(d,near+150),i});
    }
    std::sort(wanted.begin(),wanted.end());
    if(wanted.size()>ResidentLimit) wanted.resize(ResidentLimit);
    size_t count=residentChunks();
    for(size_t i=0;i<m_batches.size() && count>=ResidentLimit;++i)
        if(m_batches[i].mesh && std::none_of(wanted.begin(),wanted.end(),[i](const auto& r){return r.second==i;})) {
            m_batches[i].mesh.reset(); --count;
        }
    int uploads=0;
    for(const auto& request:wanted) {
        auto& batch=m_batches[request.second];
        if(batch.mesh) continue;
        if(count>=ResidentLimit || uploads>=2) break;
        build(batch); ++count; ++uploads;
    }
}

SceneRenderer::~SceneRenderer()
{
    for(auto& model:m_models)
        if(model.buffer) glDeleteBuffers(1,&model.buffer);
}

int SceneRenderer::gather(Model& model,Renderer& renderer,const glm::vec3& eye,bool shadow,float range) const
{
    if(!model.buffer) return 0;
    m_visible.clear();
    for(int z=int(std::floor((eye.z-range-32)/128));z<=int(std::floor((eye.z+range+32)/128));++z)
    for(int x=int(std::floor((eye.x-range-32)/128));x<=int(std::floor((eye.x+range+32)/128));++x) {
    auto cell=model.cells.find({x,z}); if(cell==model.cells.end()) continue;
    for(const auto& instance:cell->second)
        if(glm::length(glm::vec2(instance.center.x-eye.x,instance.center.z-eye.z))<range+instance.radius &&
           renderer.visibleSphere(instance.center,instance.radius,shadow))
            m_visible.push_back(instance.matrix);
    }
    if(m_visible.empty()) return 0;
    // Orphan-and-refill: the driver keeps the old storage alive for any draw
    // still reading it, so this never stalls on the pass before.
    glBindBuffer(GL_ARRAY_BUFFER,model.buffer);
    glBufferData(GL_ARRAY_BUFFER,GLsizeiptr(m_visible.size()*sizeof(glm::mat4)),m_visible.data(),GL_STREAM_DRAW);
    return int(m_visible.size());
}

void SceneRenderer::draw(Renderer& renderer,const glm::vec3& camera) const
{
    for(const auto& batch:m_batches)
        if(batch.mesh && renderer.visibleSphere(batch.center,batch.radius) && glm::length(glm::vec2(batch.center.x-camera.x,batch.center.z-camera.z))<batch.distance+batch.radius)
            renderer.draw(*batch.mesh,glm::mat4(1),batch.material);
    for(auto& model:m_models) {
        const int count=gather(model,renderer,camera,false,model.distance);
        if(!count)continue;
        for(const auto& surface:model.surfaces)
            renderer.drawInstanced(*surface.mesh,model.buffer,count,surface.material);
    }
}

void SceneRenderer::drawShadow(Renderer& renderer,const glm::vec3& focus) const
{
    for(const auto& batch:m_batches)
        if(batch.mesh && renderer.visibleSphere(batch.center,batch.radius,true) && glm::length(glm::vec2(batch.center.x-focus.x,batch.center.z-focus.z))<210+batch.radius)
            renderer.drawShadow(*batch.mesh,glm::mat4(1),batch.material);
    for(size_t i=0;i<TreeModels.size()+PropModels.size()+1;++i) {
        auto& model=m_models[i];
        const int count=gather(model,renderer,focus,true,210);
        if(!count)continue;
        for(const auto& surface:model.surfaces)
            renderer.drawShadowInstanced(*surface.mesh,model.buffer,count,surface.material);
    }
}
